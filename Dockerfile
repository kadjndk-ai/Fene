# استخدام Python 3.12
FROM python:3.12-slim

# تعيين متغيرات البيئة
ENV PYTHONUNBUFFERED=1
ENV PYTHONDONTWRITEBYTECODE=1

# إنشاء مجلد العمل
WORKDIR /app

# تثبيت الاعتماديات النظامية
RUN apt-get update && apt-get install -y \
    gcc \
    g++ \
    make \
    libffi-dev \
    libssl-dev \
    && rm -rf /var/lib/apt/lists/*

# نسخ ملف المتطلبات
COPY requirements.txt .

# تثبيت مكتبات Python
RUN pip install --no-cache-dir -r requirements.txt

# نسخ ملفات البوت
COPY . .

# إنشاء المجلدات اللازمة
RUN mkdir -p user_data sessions

# تشغيل البوت
CMD ["python", "bot.py"]
