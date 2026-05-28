from fastapi import FastAPI, HTTPException, Depends
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials, HTTPBasicCredentials
from pydantic import BaseModel
from typing import Optional, List
from datetime import datetime
from contextlib import asynccontextmanager
from databases import Database
import bcrypt
from jose import jwt, JWTError
from datetime import timedelta
import uvicorn
from fastapi.responses import HTMLResponse
from config import settings
DATABASE_URL = settings.database_url
from tasks import send_welcome_email
database = Database(DATABASE_URL)

@asynccontextmanager
async def lifespan(app: FastAPI):
    await database.connect()
    print("БД включена")

    await database.execute("""
    CREATE TABLE IF NOT EXISTS users (
        id SERIAL PRIMARY KEY,
        username TEXT NOT NULL UNIQUE,
        password TEXT NOT NULL,
        role TEXT NOT NULL DEFAULT 'user'
    )
    """)
    print("БД создана")

    # 👇 ДОБАВЬ ЭТО
    await database.execute("""
    CREATE TABLE IF NOT EXISTS todos (
        id SERIAL PRIMARY KEY,
        user_id INTEGER NOT NULL REFERENCES users(id),
        title TEXT NOT NULL,
        completed BOOLEAN NOT NULL DEFAULT FALSE,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )
    """)
    print("Таблица todos создана")

    yield

    await database.disconnect()
    print("БД отключена")
app = FastAPI(lifespan=lifespan)

class TokenService:
    def __init__(self , secret_key : str , algorithm = "HS256"):
        self.secret_key = secret_key
        self.algorithm = algorithm
    def create_token(self , user_id : int , role : str = "user"):
        payload = {
            "exp" : datetime.utcnow() + timedelta(hours=24),
            "sub" : str(user_id),
            "iat" : datetime.utcnow(),
            "role" : role
        }
        return jwt.encode(payload , self.secret_key , algorithm = self.algorithm )
    async def verify_token(self , token : str):
        try:
            payload = jwt.decode(token , self.secret_key , algorithms = [self.algorithm])
            return {"user_id" :int(payload["sub"]) , "role" : payload["role"]}
        except JWTError:
            return None

class RegisterForm(BaseModel):
    username : str
    password : str
class LoginForm(BaseModel):
    username : str
    password : str
class TodoCreate(BaseModel):
    title : str
class TodoUpdate(BaseModel):
    title :  Optional[str] = None
    completed : Optional[bool] = None
class UserRepository():
    async def create_user(self , username : str, password : str , role : str = "user") -> int:
        hashed = bcrypt.hashpw(password.encode() , bcrypt.gensalt()).decode()
        row = await database.fetch_one("INSERT INTO users (username , password , role) VALUES (:username, :password, :role) RETURNING id",{"username" : username , "password" : hashed, "role" : role} )
        return row["id"]

    async def find_by_username(self , username : str):
        row = await database.fetch_one("SELECT id , password , role FROM users where username = :username" , {"username" : username })
        if row:
            return {"id" : row[0] , "password" : row[1] , "role" : row[2]}
        return None
    async def find_by_id(self, user_id : int):
        row = await database.fetch_one("SELECT username , password , role FROM users where id = :id" , {"id" : user_id })
        if row:
            return {"username" : row[0] , "password" : row[1] , "role" : row[2]}
        return None
# для заметок
class ToDoRepository():
    async def create_todo(self , user_id : int , title : str):
        row = await database.fetch_one("INSERT INTO todos (user_id , title) VALUES (:user_id , :title) RETURNING id" , {"user_id" : user_id, "title" : title } )
        return row["id"]
    async def get_all_by_user(self , user_id : int):
        row = await database.fetch_all("SELECT id , title , completed , created_at FROM todos WHERE user_id = :user_id ORDER BY created_at DESC" , {"user_id" : user_id})
        return [{"id" : r[0] , "title" : r[1] , "completed" : r[2] , "created_at" : r[3]}for r in row]
    async def del_todo_by_user(self , todo_id : int , user_id : int):
        row = await database.fetch_one("DELETE FROM todos WHERE id = :todo_id AND user_id = :user_id RETURNING id" , {"todo_id": todo_id, "user_id" : user_id})
        return row is not None
    async def update_todo(self, user_id : int , todo_id : int , title : str = None , completed : bool = None):
        row = await database.fetch_one("UPDATE todos SET title = COALESCE(:title , title) , completed = COALESCE(:completed, completed) WHERE id = :todo_id and user_id = :user_id  RETURNING id" ,{"title" : title , "completed" : completed , "todo_id" : todo_id , "user_id" : user_id})
        return row is not None
#для работы с пользователем
class EndPoints:
    def __init__(self , user_repo : UserRepository , todo_repo : ToDoRepository , token_service : TokenService):
        self.user_repo = user_repo
        self.todo_repo = todo_repo
        self.token_service = token_service
    async def register_user(self , username : str , password : str , role : str = "user"):
        row = await self.user_repo.find_by_username(username)
        if row :
            raise HTTPException(status_code=400 , detail = "username already exists")
        user = await self.user_repo.create_user( username , password , role)
        send_welcome_email.delay(username , f"{username}@example.com")
        return{"message" : "user created successfully" , "userid" : user}
    async def login_user(self , username : str , password : str , role : str = "user"):
        user = await self.user_repo.find_by_username(username)
        if not user:
            raise HTTPException(status_code=401 , detail = "user not found")
        if not bcrypt.checkpw(password.encode() , user["password"].encode()):
            raise HTTPException(status_code=401 , detail = "password is incorrect")
        token =  self.token_service.create_token(user["id"] , user["role"])
        return{"token" : token}
    async def create_todo(self , user_id : int , title : str):
        todo = await self.todo_repo.create_todo(user_id , title)
        return{"id" : todo , "title" : title , "Message" : "todo created"}
    async def edit_todo(self , user_id : int , todo_id : int , title : str = None , completed : bool = None):
        edit_todo = await self.todo_repo.update_todo(user_id , todo_id , title , completed)
        if not edit_todo:
            raise HTTPException(status_code=404 , detail="Todo not found" )
        return{"message" : "Todo created successfully"}
    async def get_current_user(self , credentials : HTTPAuthorizationCredentials = Depends(HTTPBearer())):
        token = credentials.credentials
        payload = await token_service.verify_token(token)
        if not payload:
            raise HTTPException(status_code=401 , detail = "Invalid token")
        return payload["user_id"]
    async def getalltodos(self , user_id : int):
        all_todos = await self.todo_repo.get_all_by_user(user_id)
        return all_todos
    async def delete_todo(self , todo_id : int , user_id : int):
        deleted = await self.todo_repo.del_todo_by_user(todo_id , user_id)
        if not deleted:
            raise HTTPException(status_code=404 , detail = "Todo not found")
        return {"message" : "ToDO deleted"}


user_repo = UserRepository()
todo_repo = ToDoRepository()
token_service = TokenService(settings.secret_key)
endpoints = EndPoints(user_repo, todo_repo, token_service)

@app.post("/register")
async def register(form: RegisterForm):
    return await endpoints.register_user(form.username, form.password)

@app.post("/login")
async def login(form: LoginForm):
    return await endpoints.login_user(form.username, form.password)

@app.get("/profile")
async def profile(user_id: int = Depends(endpoints.get_current_user)):
    user = await endpoints.user_repo.find_by_id(user_id)
    return {"userid": user_id, "role": user["role"]}

@app.get("/todos")
async def get_todos(user_id : int = Depends(endpoints.get_current_user)):
    return await endpoints.getalltodos(user_id)
@app.post("/todos")
async def post_todos(todo: TodoCreate, user_id: int = Depends(endpoints.get_current_user)):
    return await endpoints.create_todo(user_id, todo.title)
@app.delete("/todos/{todo_id}")
async def del_todos(todo_id : int , user_id : int = Depends(endpoints.get_current_user)):
    return await endpoints.delete_todo(todo_id , user_id)
@app.put("/todos/{todo_id}")
async def put_todos(todo_id: int, todo: TodoUpdate, user_id: int = Depends(endpoints.get_current_user)):
    return await endpoints.edit_todo(user_id, todo_id, todo.title, todo.completed)

@app.get("/", response_class=HTMLResponse)
async def frontend():
    return """
<!DOCTYPE html>
<html lang="ru">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Todo App</title>
    <style>
        * { margin: 0; padding: 0; box-sizing: border-box; }
        body {
            background: #000;
            font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif;
            min-height: 100vh;
            display: flex;
            justify-content: center;
            align-items: center;
            padding: 20px;
        }
        .card {
            background: #0a0a0a;
            border-radius: 28px;
            padding: 40px;
            width: 100%;
            max-width: 650px;
            border: 1px solid #1c1c1c;
            box-shadow: 0 25px 40px rgba(0,0,0,0.5);
        }
        h1 { color: #fff; text-align: center; margin-bottom: 8px; font-size: 28px; }
        .subtitle { color: #555; text-align: center; margin-bottom: 32px; font-size: 14px; }
        .input-group { margin-bottom: 20px; }
        input, select {
            width: 100%;
            padding: 14px;
            background: #111;
            border: 1px solid #222;
            border-radius: 16px;
            font-size: 15px;
            color: #fff;
        }
        input:focus { outline: none; border-color: #444; }
        button {
            width: 100%;
            padding: 14px;
            background: #fff;
            color: #000;
            border: none;
            border-radius: 16px;
            font-size: 16px;
            font-weight: 600;
            cursor: pointer;
            margin-top: 8px;
        }
        .btn-outline { background: transparent; color: #fff; border: 1px solid #333; margin-top: 12px; }
        .btn-danger { background: #dc2626; color: white; }
        .btn-admin { background: #3b82f6; color: white; }
        .btn-group { display: flex; gap: 12px; margin-top: 12px; }
        .btn-group button { margin-top: 0; flex: 1; }
        .message { padding: 12px; border-radius: 14px; margin-bottom: 20px; text-align: center; font-size: 14px; }
        .error { background: rgba(220,38,38,0.15); color: #ef4444; border: 1px solid rgba(220,38,38,0.3); }
        .success { background: rgba(34,197,94,0.15); color: #22c55e; border: 1px solid rgba(34,197,94,0.3); }
        .switch { text-align: center; margin-top: 28px; color: #555; font-size: 14px; cursor: pointer; }
        .switch a { color: #fff; margin-left: 4px; }
        .profile-info { background: #0d0d0d; border-radius: 20px; padding: 24px; margin: 24px 0; text-align: center; }
        .profile-info p { margin: 10px 0; color: #aaa; }
        .todo-item {
            background: #0d0d0d;
            border-radius: 16px;
            padding: 16px;
            margin-bottom: 12px;
            border: 1px solid #1a1a1a;
            display: flex;
            justify-content: space-between;
            align-items: center;
        }
        .todo-title { font-size: 16px; color: #fff; flex: 1; }
        .todo-title.completed { text-decoration: line-through; color: #555; }
        .todo-actions { display: flex; gap: 8px; }
        .todo-actions button {
            width: auto;
            padding: 8px 16px;
            margin-top: 0;
            font-size: 12px;
        }
        .todo-checkbox {
            width: 20px;
            height: 20px;
            margin-right: 12px;
            cursor: pointer;
        }
        .todo-header {
            display: flex;
            align-items: center;
            flex: 1;
        }
        .loader {
            width: 40px;
            height: 40px;
            border: 3px solid #1a1a1a;
            border-top: 3px solid #fff;
            border-radius: 50%;
            animation: spin 0.6s linear infinite;
            margin: 20px auto;
        }
        @keyframes spin { 0% { transform: rotate(0deg); } 100% { transform: rotate(360deg); } }
        .todo-list { max-height: 400px; overflow-y: auto; margin-top: 20px; }
    </style>
</head>
<body>
<div id="root"></div>

<script>
    const API_URL = '';
    let token = localStorage.getItem('token');

    async function apiCall(url, method, body) {
        const headers = { 'Content-Type': 'application/json' };
        if (token) headers['Authorization'] = `Bearer ${token}`;
        const res = await fetch(API_URL + url, {
            method,
            headers,
            body: body ? JSON.stringify(body) : undefined
        });
        const data = await res.json();
        if (!res.ok) throw new Error(data.detail || 'Request failed');
        return data;
    }

    function showMessage(containerId, text, type) {
        const el = document.getElementById(containerId);
        if (el) {
            el.innerHTML = `<div class="message ${type}">${text}</div>`;
            setTimeout(() => el.innerHTML = '', 3000);
        }
    }

    function pageLogin() {
        return `
            <div class="card">
                <h1>📝 TODO APP</h1>
                <p class="subtitle">sign in</p>
                <div id="msgLogin"></div>
                <input type="text" id="loginUsername" placeholder="username">
                <input type="password" id="loginPassword" placeholder="password" style="margin-top:12px">
                <button onclick="doLogin()">Sign In</button>
                <div class="switch">No account? <a onclick="showRegister()">Sign Up</a></div>
            </div>
        `;
    }

    function pageRegister() {
        return `
            <div class="card">
                <h1>📝 TODO APP</h1>
                <p class="subtitle">create account</p>
                <div id="msgReg"></div>
                <input type="text" id="regUsername" placeholder="username">
                <input type="password" id="regPassword" placeholder="password">
                <input type="password" id="regConfirm" placeholder="confirm password">
                <button onclick="doRegister()">Sign Up</button>
                <div class="switch">Have account? <a onclick="showLogin()">Sign In</a></div>
            </div>
        `;
    }

    async function pageProfile() {
        try {
            const user = await apiCall('/profile', 'GET');
            return `
                <div class="card">
                    <h1>📝 TODO APP</h1>
                    <p class="subtitle">welcome back</p>
                    <div class="profile-info">
                        <p><strong>ID</strong> ${user.userid}</p>
                        <p><strong>ROLE</strong> ${user.role}</p>
                    </div>
                    <div class="btn-group">
                        <button onclick="showTodos()">My Tasks</button>
                        <button class="btn-danger" onclick="logout()">Logout</button>
                    </div>
                </div>
            `;
        } catch(e) {
            logout();
            return pageLogin();
        }
    }

    async function pageTodos() {
        try {
            const todos = await apiCall('/todos', 'GET');
            let todosHtml = '<div class="input-group"><input type="text" id="newTodoTitle" placeholder="New task..."><button onclick="createTodo()">Add Task</button></div>';
            todosHtml += '<div class="todo-list">';
            if (todos.length === 0) {
                todosHtml += '<div style="text-align:center; color:#555; padding:20px">No tasks yet. Add one!</div>';
            } else {
                todos.forEach(todo => {
                    todosHtml += `
                        <div class="todo-item" data-id="${todo.id}">
                            <div class="todo-header">
                                <input type="checkbox" class="todo-checkbox" ${todo.completed ? 'checked' : ''} onchange="toggleTodo(${todo.id}, this.checked)">
                                <span class="todo-title ${todo.completed ? 'completed' : ''}">${escapeHtml(todo.title)}</span>
                            </div>
                            <div class="todo-actions">
                                <button onclick="editTodo(${todo.id})">✏️</button>
                                <button class="btn-danger" onclick="deleteTodo(${todo.id})">🗑️</button>
                            </div>
                        </div>
                    `;
                });
            }
            todosHtml += '</div><button class="btn-outline" onclick="showProfile()">Back to Profile</button>';
            return todosHtml;
        } catch(e) {
            return `<div class="card"><div class="error">${e.message}</div><button class="btn-outline" onclick="showProfile()">Back</button></div>`;
        }
    }

    function escapeHtml(text) {
        const div = document.createElement('div');
        div.textContent = text;
        return div.innerHTML;
    }

    async function createTodo() {
        const title = document.getElementById('newTodoTitle').value;
        if (!title.trim()) {
            showMessage('msg', 'Enter task title', 'error');
            return;
        }
        try {
            await apiCall('/todos', 'POST', { title });
            showTodos();
        } catch(e) {
            showMessage('msg', e.message, 'error');
        }
    }

    async function toggleTodo(id, completed) {
        try {
            await apiCall(`/todos/${id}`, 'PUT', { completed });
            showTodos();
        } catch(e) {
            showMessage('msg', e.message, 'error');
        }
    }

    async function editTodo(id) {
        const newTitle = prompt('Enter new title:');
        if (newTitle && newTitle.trim()) {
            try {
                await apiCall(`/todos/${id}`, 'PUT', { title: newTitle });
                showTodos();
            } catch(e) {
                showMessage('msg', e.message, 'error');
            }
        }
    }

    async function deleteTodo(id) {
        if (confirm('Delete this task?')) {
            try {
                await apiCall(`/todos/${id}`, 'DELETE');
                showTodos();
            } catch(e) {
                showMessage('msg', e.message, 'error');
            }
        }
    }

    async function doLogin() {
        const username = document.getElementById('loginUsername').value;
        const password = document.getElementById('loginPassword').value;
        try {
            const data = await apiCall('/login', 'POST', { username, password });
            token = data.token;
            localStorage.setItem('token', token);
            await showProfile();
        } catch(e) {
            showMessage('msgLogin', e.message, 'error');
        }
    }

    async function doRegister() {
        const username = document.getElementById('regUsername').value;
        const password = document.getElementById('regPassword').value;
        const confirm = document.getElementById('regConfirm').value;
        if (password !== confirm) {
            showMessage('msgReg', 'Passwords do not match', 'error');
            return;
        }
        try {
            await apiCall('/register', 'POST', { username, password });
            showMessage('msgReg', 'Registered! Please login', 'success');
            showLogin();
        } catch(e) {
            showMessage('msgReg', e.message, 'error');
        }
    }

    function logout() {
        token = null;
        localStorage.removeItem('token');
        showLogin();
    }

    function showLogin() { document.getElementById('root').innerHTML = pageLogin(); }
    function showRegister() { document.getElementById('root').innerHTML = pageRegister(); }
    async function showProfile() { document.getElementById('root').innerHTML = await pageProfile(); }
    async function showTodos() { document.getElementById('root').innerHTML = await pageTodos(); }

    if (token) {
        apiCall('/profile', 'GET').then(() => showProfile()).catch(() => showLogin());
    } else {
        showLogin();
    }
</script>
</body>
</html>
    """




if __name__ == "__main__":
    print("Регистрируем эндпоинты...")
    print(app.routes)
    uvicorn.run(app, host="0.0.0.0", port=8000)





