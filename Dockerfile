# Берем официальный образ Python (slim версия весит меньше)
FROM python:3.12-slim

# Устанавливаем рабочую директорию внутри контейнера
WORKDIR /app

# Копируем только файл с зависимостями (для кэширования)
COPY requirements.txt .

# Устанавливаем зависимости
RUN pip install --no-cache-dir -r requirements.txt

# Копируем весь остальной код проекта
COPY . .

# Создаем папку для данных (базы и бэкапов)
RUN mkdir -p data backups

# Команда по умолчанию (будет переопределена в docker-compose для веба)
CMD ["python", "-m", "bot.main"]