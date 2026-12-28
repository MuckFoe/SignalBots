FROM python:3.12-slim

WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1
ENV TZ=Europe/Berlin

COPY requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r /app/requirements.txt

COPY . /app
# google_login.py is the operator's one-time login script (needs
# google-auth-oauthlib, run on the operator's machine); tests and their
# fixtures are not needed at run time either.
RUN rm -rf /app/google_login.py /app/test_*.py /app/testing_fakes.py /app/fixtures

EXPOSE 5003

CMD ["python", "app.py"]
