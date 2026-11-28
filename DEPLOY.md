# Neex — деплой на бесплатный хостинг

## Фактический деплой (Railway)

Рабочая версия: `https://neex-production.up.railway.app/`
Проект Railway: `7d007640-0d89-436d-9e86-8ec6504b9c48`, сервис `neex`.

Деплой из папки сайта через Railway CLI:
```powershell
railway up --detach -y --service neex
```

Обязательные переменные окружения сервиса:
`NEEX_ENV=prod`, `NEEX_ALLOW_REMOTE=1`, `NEEX_TRUST_PROXY=1`,
`NEEX_DESKTOP=0`, `NEEX_COOKIE_SECURE=1`, `NEEX_BASE_URL=https://neex-production.up.railway.app`,
`NEEX_SECRET=<постоянный случайный ключ>`, `NEEX_DB_URL=sqlite:////data/neex.db`.
Том `neex-volume` смонтирован в `/data` — без него база и аккаунты теряются при каждом деплое.
Почта и SMS не настроены (`console`), поэтому письма подтверждения не отправляются; аккаунт при этом работает сразу.

Ниже — исходная инструкция_for Render (альтернативный вариант).

Коротко: сайт ставится на **Render** (бесплатный веб-сервис, HTTPS и поддомен
`*.onrender.com`), база данных — **Supabase Postgres** (бесплатный тариф).
Render не хранит файлы между перезапусками, поэтому музыка и обложки —
временные, пока не подключено облачное хранилище (см. «Ограничения»).

## Что уже готово в проекте

- `requirements.txt` — зависимости для Linux-сервера.
- `render.yaml` — описание сервиса и переменных (Blueprint).
- `Procfile` — запасной вариант для Heroku-подобных платформ.
- `.env.example` — все переменные с пояснениями.
- `app.py` читает `PORT`, `NEEX_HOST`, `NEEX_BASE_URL` и включает HTTPS-cookie.

## Шаг 1. База данных Supabase

1. Создай проект на https://supabase.com (Free).
2. Открой **Project Settings → Database → Connection string → Session pooler**.
3. Скопируй строку вида:
   `postgresql://postgres.xxxx:ПАРОЛЬ@aws-0-....pooler.supabase.com:5432/postgres`
4. Это значение пойдёт в `NEEX_DB_URL`. Пароль из строки нигде не публикуй.

Таблицы создадутся сами при первом старте сервера. Миграции не нужны.

## Шаг 2. Код на GitHub

В папке проекта:

```powershell
git init
git add .
git commit -m "Neex: аккаунты, онлайн, поиск, деплой"
git branch -M main
git remote add origin https://github.com/ТВОЙ_ЛОГИН/neex.git
git push -u origin main
```

`vendor/`, `music/`, `covers/`, `.env` и база в git не попадут — это правильно.

## Шаг 3. Render

1. Зарегистрируйся на https://render.com через GitHub.
2. **New → Blueprint** → выбери репозиторий `neex`.
3. Render прочитает `render.yaml` и создаст сервис `neex` (Free, Frankfurt).
4. После первого деплоя узнай адрес вида `https://neex-xxxx.onrender.com`.
5. В **Environment** задай переменные (значения ниже).
6. Сделай **Manual Deploy → Deploy latest commit**.

Адрес `https://neex-xxxx.onrender.com` уже с HTTPS и бесплатным поддоменом.
Свой домен можно привязать позже в **Settings → Custom Domains**.

### Переменные Render

| Переменная | Значение |
| --- | --- |
| `NEEX_ENV` | `prod` |
| `NEEX_ALLOW_REMOTE` | `1` |
| `NEEX_TRUST_PROXY` | `1` |
| `NEEX_DESKTOP` | `0` |
| `NEEX_COOKIE_SECURE` | `1` |
| `NEEX_BASE_URL` | `https://neex-xxxx.onrender.com` |
| `NEEX_SECRET` | Render сгенерирует сам |
| `NEEX_DB_URL` | строка Supabase из шага 1 |
| `NEEX_MAIL_PROVIDER` | `brevo` |
| `NEEX_BREVO_API_KEY` | ключ Brevo |
| `NEEX_MAIL_FROM` | подтверждённый адрес отправителя |
| `NEEX_MAIL_FROM_NAME` | `Neex` |
| `NEEX_SMS_PROVIDER` | `smsru` |
| `NEEX_SMSRU_API_KEY` | ключ SMS.ru |
| `NEEX_GOOGLE_CLIENT_ID` | необязательно |
| `NEEX_GOOGLE_CLIENT_SECRET` | необязательно |

Если Brevo или SMS.ru ещё не подключены, поставь провайдер `console` —
коды будут только в логах Render, реальные письма и SMS не уйдут.

## Шаг 4. Почта Brevo

1. https://www.brevo.com → Free (300 писем в день).
2. **Senders & IP → Add a sender** — подтверди адрес, с которого шлём письма.
3. **SMTP & API → API Keys → Create** — это `NEEX_BREVO_API_KEY`.
4. В `NEEX_MAIL_FROM` укажи тот же подтверждённый адрес.

## Шаг 5. SMS.ru (Россия)

1. https://sms.ru → регистрация, пополнение баланса.
2. **API-ключи** — создать ключ, это `NEEX_SMSRU_API_KEY`.
3. Согласуй имя отправителя в личном кабинете (может занять время).

Отправка SMS платная. Пока ключа нет — телефонный вход работает только
в режиме `console` (код в логах).

## Шаг 6. Google OAuth (необязательно)

Нужен, только если хочешь кнопку «Продолжить с Google».

1. https://console.cloud.google.com → создать проект.
2. **APIs & Services → OAuth consent screen** — External, заполнить название.
3. **Credentials → Create credentials → OAuth client ID → Web application**.
4. **Authorized redirect URI**:
   `https://neex-xxxx.onrender.com/api/auth/google/callback`
5. Client ID и Client Secret → в переменные Render.
6. Перезапусти сервис. Кнопка появится сама.

Без этих ключей вход по email/паролю и по телефону работает как обычно.

## Ограничения бесплатного Render

- Сервис засыпает после ~15 минут без запросов; первый вход после сна
  занимает 30–60 секунд.
- 512 МБ RAM. Большие загрузки и одновременные скачивания могут не пройти.
- **Локальный диск временный.** Файлы в `music/` и `covers/` исчезают после
  деплоя или перезапуска. База в Supabase сохраняется, а аудио — нет.
  Следующий шаг для постоянного хранения — Supabase Storage (S3-совместимый
  бакет) или любой S3. Пока считай загрузки «на сессию».

## Локальный запуск после изменений

```powershell
python -m pip install -r requirements.txt
python app.py
```

Откроется `http://127.0.0.1:7817/`. Локально база — `data/neex.db`,
письма и SMS-коды — в `data/neex.log`.

## Что делает пользователь, а что ассистент

**Пользователь:** создаёт аккаунты Supabase, Render, Brevo, SMS.ru, Google
Cloud; вставляет ключи в Render; делает `git push`.

**Ассистент (уже сделано):** код приложения, авторизация, онлайн-счётчик,
поиск с предпросмотром, конфиги `render.yaml` / `requirements.txt` /
`Procfile` / `.env.example`, инструкция, APK-проект и ярлык для Windows.
