# Neex — как сделать установленное приложение (EXE)

Готовый релиз: https://github.com/neex-LAB/neex/releases/tag/v1.0-online
Прямая ссылка на EXE: https://github.com/neex-LAB/neex/releases/download/v1.0-online/NeexOnline.exe

`NeexOnline.exe` — это десктопная обёртка (`neex_online.py`, pywebview), которая открывает онлайн-Neex в нативном окне. Данные общие для всех пользователей.

Сейчас есть два разных «приложения»:

1. **Онлайн-версия** — сайт на `https://neex-production.up.railway.app/`.
   Для телефона это APK-обёртка (WebView) в папке `android/`: она просто открывает сайт.
   APK можно выложить на GitHub Releases как файл `.apk` — пользователи скачивают и ставят.

2. **Локальная версия** — Python-сервер в этой папке. Её можно собрать в `.exe`
   через PyInstaller. Это будет то же самое локальное приложение: при запуске оно
   поднимает сервер и открывает окно браузера. У него **своя база**, аккаунты не
   общие с онлайн-сайтом.

## Сборка EXE (Windows)

```powershell
python -m pip install pyinstaller
pyinstaller --onefile --noconsole --name Neex ^
  --add-data "index.html;." ^
  --add-data "assets;assets" ^
  --add-data "covers;covers" ^
  --add-data "music;music" ^
  --add-data "vendor;vendor" ^
  app.py
```

Готовый файл: `dist\Neex.exe`.

Важно:
- `data\` и `.env` не включайте — это личные данные и секреты.
- Если `vendor` большой, можно убрать `--add-data "vendor;vendor"` — тогда
  скачивание из YouTube/RuTube работать не будет, но плеер и локальные файлы — да.
- Первый запуск может занять 10–20 секунд: распаковка onefile и инициализация БД.

## Публикация на GitHub

1. Создайте репозиторий, например `neex-app`.
2. **Releases → Draft a new release** → прикрепите `Neex.exe` (и/или `app-debug.apk`).
3. Пользователь открывает релиз, скачивает файл и запускает его.

Для Android вместо EXE прикрепите `android/app/build/outputs/apk/debug/app-debug.apk`,
собранный в Android Studio. Перед сборкой проверьте
`android/app/src/main/res/values/strings.xml`: там должен быть адрес
`https://neex-production.up.railway.app/`.

## Что выбрать

- Нужно, чтобы все пользователи видели одних и тех же людей, чат и подарки, — используйте онлайн-ссылку или APK.
- Нужно автономное приложение с личными данными на своём компьютере — EXE.
