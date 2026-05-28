from celery_app import celery_app
import time
@celery_app.task
def send_welcome_email(username: str , email : str):
    """Имитация отправки письма"""
    print(f"[BACKEND] Отправка письма пользователю {username} на почту {email}")
    time.sleep(1.5)
    print(f"[BACKEND] Письмо отправлено {username}")
    return f"Email sent to {email}"

