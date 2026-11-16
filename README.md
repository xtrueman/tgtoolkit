# Telegram toolkit

CLI для личного Telegram-аккаунта, дополняющий возможности отдельно подключённого Telegram-MCP: экспорт, вложения, аудио,
участники, контакты и управление диалогами. Работа через async API Telethon без БД.
Исходная ревизия сохранена тегом `pre-telegram-toolkit-2026-10-13`.

## Установка

Python 3.12+:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

В `config/local.yaml` перечислите аккаунты в `tgaccs`; ключ — имя аккаунта, а внутри каждого укажите
`api_id`, `api_hash` и авторизованную `session_string`:

```yaml
tgaccs:
  xtrueman:
    api_id: "API_ID"
    api_hash: "API_HASH"
    session_string: "STRING_SESSION"
  alexkam:
    api_id: "API_ID"
    api_hash: "API_HASH"
    session_string: "STRING_SESSION"
```

По умолчанию используется первый аккаунт. Для другого передайте `--account alexkam` в CLI или
`account: "alexkam"` в параметрах MCP-инструмента. `mcp_server.py --account alexkam` меняет
аккаунт по умолчанию для сервера; отдельный вызов MCP может его переопределить.
Секреты не попадают в Git. Настройки загружаются через `src/config.py` из публичных YAML и затем `local.yaml`.
Прокси HTTP/SOCKS/MTProto и логирование настраиваются в `config/app.yaml`.
Для первичной авторизации используйте отдельный `bin/tgaccreds.py`; остальные команды не запрашивают телефон или код.

Для расшифровки необязательно установить `faster-whisper`; на Apple MPS — `openai-whisper` и FFmpeg.
Модели загружаются лениво при первой расшифровке.

## Получение credentials аккаунта

```bash
python3 bin/tgaccreds.py +79991234567
python3 bin/tgaccreds.py +79991234567 12345
python3 bin/tgaccreds.py +79991234567 12345 0123456789abcdef0123456789abcdef
python3 bin/tgaccreds.py +79991234567 --output data/accounts/other-account.yaml
python3 bin/tgaccreds.py +79991234567 --qr
```

Утилита автономна: не импортирует config.py и общий клиент тулкита, не читает настройки,
прокси или существующую сессию. Папка config/ для её работы не нужна. Опции --new-app нет.

Позиционные аргументы идут в порядке `phone api_id api_hash`; каждый из них необязателен.
Непереданные значения запрашиваются интерактивно. `api_id` должен быть положительным целым числом,
`api_hash` — строкой из 32 шестнадцатеричных символов. Их получают в
[API development tools](https://my.telegram.org/apps). Код входа и при необходимости пароль 2FA вводятся интерактивно.
Скрипт не создаёт API-приложения или новые Telegram-аккаунты: он получает сессию существующего аккаунта.
Номер телефона — необязательный позиционный аргумент; без него запрашивается интерактивно.
Код входа вводится открыто; пароль 2FA и запрашиваемый интерактивно api_hash — скрыто.
Перед запросом кода и после ответа Telegram выводятся логи; ответ указывает способ доставки кода.
Если код не пришёл, введите `resend` вместо кода: повторный запрос в той же сессии использует
предложенный Telegram запасной способ после указанной сервером задержки. Если запасной способ отсутствует,
это явно выводится в логе; принудительного переключения на SMS нет. За запуск разрешено до двух повторных запросов.
Запускайте в интерактивном терминале.

Если Telegram сообщает об отправке в приложение, а код не приходит, используйте `--qr`.
QR-код появится прямо в терминале. На телефоне откройте Telegram нужного аккаунта → Настройки →
Устройства → Подключить устройство, отсканируйте QR-код и подтвердите вход. Код входа при этом не запрашивается;
пароль 2FA, если включён, вводится в терминале. Истёкший QR обновляется автоматически.
`--qr-timeout 180` задаёт общее время ожидания подтверждения. Сканировать нужно с аккаунта с указанным номером:
при несовпадении новая сессия отзывается и credentials не сохраняются. Для QR нужна зависимость `qrcode` из requirements.txt.

Результат — отдельный YAML с аккаунтом в секции `tgaccs` и полями `api_id`, `api_hash`, `session_string`.
Имя аккаунта задаёт `--account`; без него используется Telegram username или `user_ID`.
По умолчанию файл сохраняется в `data/accounts/tgaccreds-USER_ID.yaml` внутри репозитория,
с числовым суффиксом, если имя уже занято. Права файла — `0600`; stdout содержит только путь.
`--output` задаёт другой файл, `--overwrite` разрешает его полную замену без чтения/слияния содержимого.
`--timeout` ограничивает отдельный запрос Telegram, а не время ручного ввода.
Полученные credentials утилита не применяет к конфигам тулкита автоматически.

## Общий интерфейс

Пять рабочих точек входа: `chats.py`, `dialog.py`, `message.py`, `send_msgs.py`, `contacts.py`;
`tgaccreds.py` — отдельная утилита авторизации.
Скрипт выбирает сущность, подкоманда — действие. `user.py` не используется.

- `--chat-id` — знаковый ID диалога, как в MCP; `--channel-id` — положительный ID канала/супергруппы;
  `--user-id` — положительный ID пользователя. Эти параметры и `--username` взаимоисключающие.
- `--username` принимает username, Telegram-ссылку или `me` для «Избранного».
  Для неизвестных аккаунту сущностей можно передать `--access-hash` вместе с `--user-id`/`--channel-id`.
  Неоднозначные числовые ID не преобразуются в другой тип автоматически.
- `--message-id` используется только вместе с целевым диалогом.
- `--format json|text` выбирает вывод; по умолчанию JSON. `--output` записывает результат в файл.
  Логи идут в stderr. Параметры указываются после подкоманды.
- `--quiet`, `--verbose`, `--timeout` — общие параметры; timeout ограничивает всю операцию в секундах.
- `--dry-run` у изменяющих действий показывает цели без записи в Telegram.
- Отбор истории: `--since`, `--until` — ISO 8601 с часовым поясом, период `[since, until)`;
  `--after-id`, `--before-id` — исключающие границы; `--limit`, `--topic` — ограничение и тема форума.
- Код выхода: `0` — успех, `1` — ошибка/частичное выполнение, `2` — неверные аргументы, `130` — прерывание.
  При FloodWait выполнение останавливается и возвращает требуемую паузу; отправки не повторяются автоматически.

Все команды ниже реализованы. Старые точки входа заменены новым интерфейсом.

## chats.py — список диалогов

- `list`: список, поиск по названию/username, отбор типа, архива и непрочитанных. Экспорт списка через `--output`.
  `--type all|user|group|channel`, `--search`, `--archived true|false`, `--unread`, `--exclude-muted`, `--limit`.
- `clean-empty`: удаляет только личные диалоги, вся история которых состоит из уведомлений о регистрации контакта.
  Проверяет всю историю, а не последние 20 сообщений. Поддерживает фильтры списка и `--dry-run`.
- `create`: создаёт группу или канал, может взять название и описание из исходного чата.
  `--type supergroup|channel`, `--title`, `--about`, `--from-chat-id`.

```bash
bin/chats.py list --search работа --type channel --output chats.json
bin/chats.py list --unread --exclude-muted
bin/chats.py clean-empty --dry-run
bin/chats.py create --type supergroup --from-chat-id=-1001234567890 --title "Новая группа" --dry-run
```

## dialog.py — конкретный диалог

- `export`: полная история в Markdown или JSONL, с авторами, датами, ответами, альбомами и метаданными медиа.
  `--output` обязателен; `--export-format markdown|jsonl`, параметры отбора истории.
- `unread`: непрочитанные входящие сообщения по границе прочтения, а не по числу последних сообщений.
  `--include-muted` включает замьюченный диалог и темы.
- `participants`: участники/подписчики с ID, username и доступной датой вступления.
  `--only-usernames` выводит username или `<user_id>`; `--limit` ограничивает число участников.
- `invite`: добавление пользователей по `--user-ids`, `--usernames` или JSON `--users-file`.
  Ошибки приватности возвращаются по каждому пользователю; доступность определяется правами аккаунта.
- `clean-service`: поиск и удаление служебных сообщений, с отбором истории и `--dry-run`.
- `mark-read`: пометка до `--through-message-id`; без него — до последнего сообщения.
- `transfer`: перенос выбранной истории в другой чат. `--to-chat-id` обязателен;
  `--mode forward|copy`, `--original-date`, `--delay`. Альбомы сохраняются целиком, включая элементы за границами отбора, если выбран хотя бы один элемент.
  Создаёт новые сообщения; исходные авторы и даты при copy не сохраняются как Telegram-метаданные.
- `download`: скачивание выбранных вложений. `--type` — список через запятую:
  `all,photo,video,document,voice,audio,video-note,sticker,gif`; `--output` — каталог.
  Имена включают chat_id/message_id. Манифест `manifest.json` связывает файлы с сообщениями;
  повторный запуск пропускает уже сохранённые оригиналы, `--overwrite` скачивает заново.
- `settings`: архив и уведомления; `--archived true|false`, `--muted true|false`.

```bash
bin/dialog.py export --chat-id=-1001234567890 --output dialog.md
bin/dialog.py export --chat-id=-1001234567890 --export-format jsonl --output dialog.jsonl
bin/dialog.py unread --chat-id=-1001234567890
bin/dialog.py participants --channel-id 1234567890 --output subscribers.json
bin/dialog.py invite --chat-id=-1001234567890 --user-ids 123456789 987654321 --dry-run
bin/dialog.py invite --chat-id=-1001234567890 --users-file missing.json --dry-run
bin/dialog.py clean-service --chat-id=-1001234567890 --dry-run
bin/dialog.py mark-read --chat-id=-1001234567890 --through-message-id 250 --dry-run
bin/dialog.py transfer --chat-id=-1001234567890 --to-chat-id=-1009876543210 --mode forward --dry-run
bin/dialog.py download --chat-id=-1001234567890 --type voice,audio --output downloads/
bin/dialog.py settings --chat-id=-1001234567890 --archived true --muted true --dry-run
```

## message.py — сообщение и его вложения

- `dump`: полный JSON Telegram-объекта, включая formatting entities и медиа.
- `download`: оригинальное вложение; `--album` скачивает все элементы того же альбома.
- `transcribe`: скачивает аудио во временный каталог и расшифровывает полный текст без обрезки.
  Поддерживает также локальный `--file` вместо chat_id/message_id.
  `--model`, `--language`, `--device`, `--compute-type` переопределяют конфиг аудио.
- `react`: установка реакции через `--emoji` или `--custom-emoji-id`; `--remove` убирает реакцию аккаунта.
- `pin`: закрепление, `--unpin` открепляет; уведомления выключены, `--notify` включает их.

```bash
bin/message.py dump --chat-id=-1001234567890 --message-id 250 --output message.json
bin/message.py download --chat-id=-1001234567890 --message-id 250 --album --output downloads/
bin/message.py transcribe --chat-id=-1001234567890 --message-id 250 --output voice.txt
bin/message.py transcribe --file voice.ogg --language ru --output voice.txt
bin/message.py react --chat-id=-1001234567890 --message-id 250 --emoji 👍 --dry-run
bin/message.py pin --chat-id=-1001234567890 --message-id 250 --dry-run
```

## send_msgs.py — отправка

Сохраняется старый вызов `"Текст" @user1 @user2`. Новый интерфейс поддерживает один диалог по общим
аргументам ID или несколько адресатов через `--user-ids`/`--usernames`.

- `--text` или `--text-file` — взаимоисключающие источники текста; `--reply-to` — ID сообщения для ответа.
- `--files` — локальные вложения; `--album` объединяет 2–10 фото/видео; `--as-file` отправляет документами.
- `--voice`, `--video-note` — голосовое сообщение или кружок; один соответствующий файл.
- `--caption` — подпись вложений; `--parse-mode plain|html|markdown` — форматирование, по умолчанию plain.
- `--entities-file` — JSON-массив formatting entities, включая custom emoji; offsets/lengths в UTF-16.
- `--delay` — пауза между отправками; отчёт содержит отправленные ID и ошибки по адресатам.

```bash
bin/send_msgs.py "Текст" @user1 @user2 --delay 3
bin/send_msgs.py --chat-id=-1001234567890 --text "Ответ" --reply-to 250 --dry-run
bin/send_msgs.py --user-ids 123456789 987654321 --text-file text.txt --dry-run
bin/send_msgs.py --chat-id=-1001234567890 --files photo1.jpg photo2.jpg --album --caption "Фото" --dry-run
bin/send_msgs.py --user-id 123456789 --files voice.ogg --voice --dry-run
bin/send_msgs.py --username me --text-file post.txt --entities-file entities.json --dry-run
```

Формат custom emoji: `[{"_": "MessageEntityCustomEmoji", "offset": 0, "length": 2, "document_id": 123456789}]`.
JSON-файлы проверяются до подключения к Telegram. Реальная отправка зависит от формата медиа и прав аккаунта.

## contacts.py — контакты и сравнение

- `list`: контакты аккаунта; `--with-dialog` выбирает контакты с существующим диалогом,
  а не пользователей со статусом online.
- `compare`: локальное сравнение JSON-файлов по ID. `--contacts`, `--participants`,
  `--mode missing|common`. Принимает массивы числовых ID, объектов с `user_id`/`telegram_id`/`id`
  и JSON-результаты команд toolkit. Подключения к Telegram не требует.
- `add`: добавление по ID/username, `--first-name` обязателен; `--last-name`, `--phone` необязательны.
- `delete`: удаление контакта по ID/username.

```bash
bin/contacts.py list --with-dialog --output contacts.json
bin/contacts.py compare --contacts contacts.json --participants subscribers.json --mode missing --output missing.json
bin/contacts.py add --user-id 123456789 --first-name Иван --dry-run
bin/contacts.py delete --user-id 123456789 --dry-run
```

## Использование вместе с Telegram-MCP

Это самостоятельный CLI-тулкит. Для его работы не нужен отдельный сервер или фоновый процесс.
Агент использует доступные инструменты отдельно подключённого Telegram-MCP, а для недостающих
операций запускает скрипты из `bin/` через shell. Этот порядок описан в глобальном скилле `telegram-toolkit`.
Скилл не регистрирует серверы и не запускает их. Доступность и набор инструментов внешнего MCP проверяются отдельно.
CLI не имеет подкоманд history/search/get/edit/forward/delete для отдельных сообщений.
Чтение и экспорт сами по себе не помечают историю прочитанной.

Перенос из `trueman_channel_subscribers` выполняется в общие процедурные модули `src/`.
Старые скрипты этого репозитория заменяются новыми точками входа; второй репозиторий не изменяется.
Копирование аватара не входит в создание по образцу: фото аккаунта не меняется.

## Проверки

```bash
pip install pytest flake8
make test
make lint
```

Проверки используют подставной Telegram-клиент и не выполняют отправки или изменения реального аккаунта.
