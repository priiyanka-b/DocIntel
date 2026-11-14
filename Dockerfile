FROM python:3.12-slim
WORKDIR /srv
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app app
COPY static static
COPY eval eval
COPY run.py .
ENV DOCINTEL_DATA=/data
EXPOSE 8000
CMD ["python", "run.py", "--host", "0.0.0.0"]
