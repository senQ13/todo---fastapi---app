import pytest
from httpx import AsyncClient, ASGITransport
from main import app, database

transport = ASGITransport(app=app)

@pytest.mark.asyncio
async def test_register():
    await database.connect()
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        response = await ac.post("/register", json={
            "username": "test",
            "password": "test12345"
        })
        assert response.status_code == 200
        assert response.json()["message"] == "user created successfully"
    await database.disconnect()

@pytest.mark.asyncio
async def test_register_duplicate():
    await database.connect()
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        await ac.post("/register", json={
            "username": "duplicate",
            "password": "123"
        })
        response = await ac.post("/register", json={
            "username": "duplicate",
            "password": "123"
        })
        assert response.status_code == 400
        assert response.json()["detail"] == "username already exists"
    await database.disconnect()

@pytest.mark.asyncio
async def test_login_successful():
    await database.connect()
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        await ac.post("/register", json={
            "username": "user",
            "password": "password"
        })
        response = await ac.post("/login", json={
            "username": "user",
            "password": "password"
        })
        assert response.status_code == 200
        assert "token" in response.json()
    await database.disconnect()

@pytest.mark.asyncio
async def test_login_wrong_password():
    await database.connect()
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        await ac.post("/register", json={
            "username": "wronguser",
            "password": "123"
        })
        response = await ac.post("/login", json={
            "username": "wronguser",
            "password": "wrong"
        })
        assert response.status_code == 401
        assert response.json()["detail"] == "password is incorrect"
    await database.disconnect()

@pytest.mark.asyncio
async def test_profile_unauthorized():
    await database.connect()
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        response = await ac.get("/profile")
        assert response.status_code == 401
    await database.disconnect()

@pytest.mark.asyncio
async def test_profile_with_token():
    await database.connect()
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        await ac.post("/register", json={
            "username": "profileuser",
            "password": "123"
        })
        login_resp = await ac.post("/login", json={
            "username": "profileuser",
            "password": "123"
        })
        token = login_resp.json()["token"]
        response = await ac.get("/profile", headers={
            "Authorization": f"Bearer {token}"
        })
        assert response.status_code == 200
        assert "userid" in response.json()
        assert "role" in response.json()
    await database.disconnect()