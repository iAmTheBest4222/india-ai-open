import asyncio

from sqlalchemy import select

from app.core.config import get_settings
from app.core.security import hash_password
from app.db.session import SessionLocal
from app.models import User


async def main() -> None:
    settings = get_settings()
    if len(settings.admin_password) < 12:
        raise SystemExit("Set ADMIN_PASSWORD (at least 12 characters) in .env before seeding.")
    async with SessionLocal() as session:
        user = await session.scalar(select(User).where(User.email == settings.admin_email.lower()))
        if user is None:
            session.add(User(email=settings.admin_email.lower(), password_hash=hash_password(settings.admin_password), role="admin"))
            await session.commit()
            print(f"Created admin account {settings.admin_email}")
        else:
            print(f"Admin account {settings.admin_email} already exists")


if __name__ == "__main__":
    asyncio.run(main())
