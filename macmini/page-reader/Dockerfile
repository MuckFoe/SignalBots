# Page reader on the bots VM (spec 015, moved from the Mac mini 2026-12-31): the same reader.py,
# with the installed Google Chrome, visible on a virtual screen (Xvfb), not headless. No disguise:
# Chrome's own user agent, de-DE, Berlin time, a fresh profile per load.
FROM python:3.12-slim-bookworm

ENV DEBIAN_FRONTEND=noninteractive TZ=Europe/Berlin LANG=de_DE.UTF-8 LC_ALL=de_DE.UTF-8

# Chrome from Google's signed apt repository, so apt checks its signature.
RUN apt-get update \
 && apt-get install -y --no-install-recommends ca-certificates curl gnupg locales tzdata xvfb xauth libatomic1 \
      fonts-liberation fonts-dejavu-core fonts-noto-color-emoji \
 && sed -i 's/^# *de_DE.UTF-8/de_DE.UTF-8/' /etc/locale.gen && locale-gen \
 && install -d -m 0755 /etc/apt/keyrings \
 && curl -fsSL https://dl.google.com/linux/linux_signing_key.pub | gpg --dearmor -o /etc/apt/keyrings/google-chrome.gpg \
 && echo "deb [arch=amd64 signed-by=/etc/apt/keyrings/google-chrome.gpg] https://dl.google.com/linux/chrome/deb/ stable main" \
      > /etc/apt/sources.list.d/google-chrome.list \
 && apt-get update && apt-get install -y --no-install-recommends google-chrome-stable \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY reader.py .

# The ledger (~/page-reader/loads.json) lives in /data, a named volume, so the caps survive restarts.
RUN useradd -u 1000 -m -d /data reader
USER reader
ENV PYTHONUNBUFFERED=1 HOME=/data PAGE_READER_HOST=0.0.0.0 PAGE_READER_PORT=8765 PAGE_READER_TOKEN_FILE=/run/page-reader-token
EXPOSE 8765
CMD ["xvfb-run", "-a", "-s", "-screen 0 1920x1080x24", "python", "reader.py"]
