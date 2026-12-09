import asyncio
import shutil
import logging
from datetime import datetime
from pathlib import Path

logger = logging.getLogger(__name__)

async def create_backup() -> None:
    db_path = Path("data/helpdesk.db")
    if not db_path.exists():
        logger.warning("Файл БД не найден, бэкап не создан.")
        return

    backup_dir = Path("backups")
    backup_dir.mkdir(exist_ok=True)

    timestamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
    backup_path = backup_dir / f"helpdesk_{timestamp}.db"

    try:
        await asyncio.to_thread(shutil.copy2, db_path, backup_path)
        logger.info(f"✅ Создан бэкап БД: {backup_path}")

        backups = sorted(backup_dir.glob("helpdesk_*.db"), key=lambda x: x.stat().st_mtime)
        for old_backup in backups[:-7]:
            old_backup.unlink()
            logger.info(f"🗑 Удален старый бэкап: {old_backup}")
    except Exception as e:
        logger.error(f"❌ Ошибка при создании бэкапа: {e}")

async def backup_scheduler() -> None:
    while True:
        await create_backup()
        await asyncio.sleep(24 * 60 * 60)