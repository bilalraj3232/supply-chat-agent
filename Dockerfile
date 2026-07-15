FROM python:3.12-slim

WORKDIR /app

# Install dependencies
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Copy app
COPY . .

# Create data directory for persistent SQLite
RUN mkdir -p /app/data

# Expose port (Back4App sets PORT env var)
EXPOSE 8080

# Run the app
CMD ["python", "main.py"]
