# Neex для Android

Это готовый проект Android Studio: тонкая WebView-обёртка вокруг сайта Neex.
Приложение не хранит музыку у себя — всё делает сервер (аккаунты, плейлисты,
поиск, плеер).

## Что уже есть

- `app_url` в `app/src/main/res/values/strings.xml` — адрес сайта.
- Тёмный фон, статус-бар и навигация под дизайн Neex.
- Кнопка «Назад» листает историю сайта, затем закрывает приложение.
- Загрузка файлов с телефона (выбор аудио) поддерживается.
- Внешние ссылки (YouTube, RuTube, SoundCloud, архив) открываются в браузере.
- Google-вход в APK скрыт автоматически: Google запрещает OAuth в WebView.

## Что нужно установить

1. **Android Studio** — https://developer.android.com/studio
2. При первом запуске Android Studio сама скачает Android SDK и Gradle.

## Сборка

1. Открой папку `android/` в Android Studio: **File → Open**.
2. Дождись синхронизации Gradle (первый раз 5–15 минут).
3. В `app/src/main/res/values/strings.xml` замени `app_url` на свой адрес:
   ```xml
   <string name="app_url" translatable="false">https://neex-xxxx.onrender.com/</string>
   ```
4. **Build → Build Bundle(s) / APK(s) → Build APK(s)**.
5. Готовый файл: `android/app/build/outputs/apk/debug/app-debug.apk`.
6. Перекинь APK на телефон и установи (разреши установку из неизвестных источников).

Debug-APK подписан автоматически и сразу ставится. Для публикации в Google Play
нужен release-ключ:

```powershell
keytool -genkey -v -keystore neex-release.jks -keyalg RSA -keysize 2048 -validity 10000 -alias neex
```

Затем в Android Studio: **Build → Generate Signed Bundle / APK → APK**, выбери
созданный `neex-release.jks`. Файл ключа и пароли храни отдельно, не в git.

## Если сайт ещё не задеплоен

Можно собрать APK для локальной сети: укажи `app_url` вида
`http://192.168.1.10:7817/` (IP компьютера), запусти `python app.py` и разреши
доступ в брандмауэре. Но `usesCleartextTraffic="false"` в манифесте блокирует
HTTP — для локальной отладки временно поставь `true`.

## Ограничения

- Это WebView, а не PWA: APK занимает мало, но требует интернет.
- Google-вход недоступен внутри приложения — используй email/пароль или телефон.
- Push-уведомлений нет.
