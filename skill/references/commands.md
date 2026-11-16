# Команды Telegram toolkit

Репозиторий: `/Users/trueman/devel/tgtoolkit`.
Устанавливай этот путь как workdir каждого вызова. Запускай скрипты напрямую по пути
`~/devel/tgtoolkit/bin/<script>.py`, без явного интерпретатора. Если нужен `.venv`, добавь
его каталог `bin` в PATH для данного вызова. `/absolute/path/...` и ID — примеры.
Не выполняй записывающие примеры без соответствующего поручения пользователя.
CLI-команды доступны напрямую; локальный MCP-клиент запускает сервер по stdio для одного вызова.
Внешний Telegram-MCP, если подключён, используется отдельно; проверяй его инструменты и аккаунт.

## Общие аргументы

| Аргумент | Значение |
|---|---|
| `--account alexkam` | Ключ аккаунта в tgaccs файла config/local.yaml; без него первый аккаунт, сейчас xtrueman |
| `--chat-id=-1001234567890` | Знаковый ID из MCP или chats.py list; группа/канал или положительный ID личного диалога |
| `--channel-id 1234567890` | Положительный ID канала/супергруппы |
| `--user-id 123456789` | Положительный ID пользователя |
| `--username @name` | Username, Telegram-ссылка или `me` |
| `--access-hash 123` | Только вместе с user-id/channel-id; использовать уже известный hash |
| `--format json` / `--format text` | Структурированный JSON по умолчанию или текст; исключение — transcribe |
| `--output /absolute/path/result.json` | Файл результата; для download — каталог, для export — файл истории |
| `--quiet` / `--verbose` | Взаимоисключающие настройки логов в stderr |
| `--timeout 600` | Положительное число секунд на всю операцию, включая подключение |
| `--dry-run` | План вместо изменения Telegram; доступен на перечисленных ниже записывающих командах и download |

chat-id/channel-id/user-id/username взаимоисключающие. Общие параметры идут после подкоманды;
`--account` также допускается перед ней. У send_msgs.py и tgaccreds.py подкоманд нет.
У tgaccreds.py `--account` задаёт имя нового YAML, не выбирает рабочую сессию.
user.py отсутствует; авторизация вынесена в tgaccreds.py.

```bash
~/devel/tgtoolkit/bin/chats.py list --account alexkam --limit 30
~/devel/tgtoolkit/bin/mcp_client.py chats_list '{"account":"alexkam","limit":30}'
~/devel/tgtoolkit/bin/mcp_client.py chats_list '{"limit":30}' --account alexkam
```

### Отбор истории

Поддерживается у dialog.py export/clean-service/transfer/download:

- `--since 2026-10-01T00:00:00+04:00`, `--until 2026-10-15T00:00:00+04:00`: `[since, until)`.
- `--after-id 100`, `--before-id 300`: обе границы исключающие, 0 означает отсутствие границы.
- `--limit 100`: число просмотренных сообщений; для download не число вложений.
- `--topic 12`: история темы форума.

Коды выхода: 0 — успех; 1 — ошибка/частичное выполнение; 2 — неверные аргументы; 130 — прерывание.
JSON-отчёты могут содержать failed, stopped, skipped, retry_after и items/users со статусами.
Не считай ненулевой код успешным завершением всей операции.

## chats.py — список диалогов

| Подкоманда | Функция | Аргументы |
|---|---|---|
| `list` | Список и экспорт метаданных диалогов | `--type all/user/group/channel`, `--search`, `--archived true/false`, `--unread`, `--exclude-muted`, `--limit`; общие параметры |
| `clean-empty` | Удаление личных диалогов, вся история которых состоит из уведомлений регистрации контакта | Те же фильтры; `--dry-run`; проверяет всю историю, пропускает «Избранное» |
| `create` | Создание канала или супергруппы | `--type supergroup/channel`, `--title`, `--about`, `--from-chat-id`, `--dry-run`; нужен title или from-chat-id |

### list — поиск, фильтры и сохранение списка

Команда получает диалоги настроенного аккаунта непосредственно из Telegram.
По умолчанию возвращает все типы, включая архив, без ограничения числа результатов.
Для конкретного диалога начни с `--search`; для краткого обзора используй `--limit`.

| Аргумент | Как работает |
|---|---|
| `--search "Иван"` | Подстрока в названии/имени или username без учёта регистра; не поиск сообщений |
| `--search ivanov` | Поиск по username; передавай без `@` и без Telegram-ссылки |
| `--type user/group/channel` | Только личные диалоги, группы (включая супергруппы) или каналы; `all` — любой тип |
| `--archived true/false` | Только архив / только диалоги вне архива; без аргумента — оба |
| `--unread` | Только диалоги с непрочитанными сообщениями |
| `--exclude-muted` | Исключить диалоги с отключёнными уведомлениями |
| `--limit 30` | Максимум 30 совпадений после фильтров; положительное число. Для полного списка убери аргумент, `0` недопустим |
| `--format text` | Строка на диалог; по умолчанию JSON с массивом `dialogs` |
| `--output /absolute/path/dialogs.json` | Записать результат в файл вместо stdout; формат выбирается через `--format`, не расширением |

Фильтры совмещаются: `--search работа --type group` найдёт только группы с этой подстрокой.
`--limit` ограничивает число совпадений, а не просмотренных диалогов; у команды нет `--offset` или `--page`.
Если нужен полный список, не подменяй его ограниченной выборкой. При FloodWait или прерывании
не называй список полным; успешный полный результат должен завершиться с кодом 0 без `--limit`.

Каждый элемент `dialogs` содержит `chat_id`, `entity_id`, `title`, `username`, `type`,
`unread_count`, `last_message_id`, `has_topics`. У диалога может не быть username.
Для следующих команд копируй `chat_id` в `--chat-id`; не подставляй вместо него `entity_id`
и не добавляй к ID префикс самостоятельно. Для отрицательного ID удобна форма `--chat-id=-1001234567890`.

```bash
~/devel/tgtoolkit/bin/chats.py list --search работа --type group --limit 50
~/devel/tgtoolkit/bin/chats.py list --search ivanov --type user --format text
~/devel/tgtoolkit/bin/chats.py list --type channel --archived false --format text
~/devel/tgtoolkit/bin/chats.py list --archived true
~/devel/tgtoolkit/bin/chats.py list --unread --exclude-muted
~/devel/tgtoolkit/bin/chats.py list --output /absolute/path/dialogs.json
```

### Создание и очистка диалогов

create может взять название и описание из группы/канала, но не копирует аватар,
подписчиков или историю. clean-empty реально удаляет диалоги без dry-run.

```bash
~/devel/tgtoolkit/bin/chats.py clean-empty --dry-run
~/devel/tgtoolkit/bin/chats.py create --type supergroup --from-chat-id=-1001234567890 --title "Новая группа" --dry-run
~/devel/tgtoolkit/bin/chats.py create --type channel --title "Канал" --about "Описание" --dry-run
```

## dialog.py — конкретный диалог

У всех действий требуется один из общих аргументов адресата.

| Подкоманда | Функция | Дополнительные аргументы |
|---|---|---|
| `export` | История с авторами, датами, ответами, темами, альбомами и медиа-метаданными | Обязательный `--output`; `--export-format markdown/jsonl` (markdown по умолчанию); отбор истории |
| `unread` | Входящие сообщения после границы прочтения | `--include-muted`, `--limit`; обычное чтение не меняет границу |
| `participants` | Участники группы / доступные подписчики канала | `--limit`, `--only-usernames`, общий output; joined_date при доступности |
| `invite` | Добавление пользователей в группу/канал | Один источник: `--user-ids 1 2`, `--usernames @one @two` или `--users-file /absolute/path/users.json`; `--delay 1`, `--dry-run` |
| `clean-service` | Выбор и удаление служебных сообщений | Отбор истории; `--dry-run`; удаление выполняется для всех, если разрешено Telegram |
| `mark-read` | Изменение состояния прочтения | `--through-message-id 250`; без него — последнее сообщение; `--dry-run` |
| `transfer` | Перенос выбранной истории в другой чат с сохранением альбомов | Обязательный `--to-chat-id`; `--mode forward/copy`, `--original-date` только для copy, `--delay 3`, отбор истории, `--dry-run` |
| `download` | Сохранение оригиналов выбранных вложений | Обязательный `--output`-каталог; `--type`, `--overwrite`, отбор истории, `--dry-run` |
| `settings` | Архивирование и уведомления | `--archived true/false`, `--muted true/false`; нужен хотя бы один; `--dry-run` |

Для участников нельзя гарантировать полный список, если он недоступен аккаунту.
invite возвращает ошибки по пользователям и останавливается при ограничении Telegram.
transfer создаёт новые сообщения; при copy исходные авторы/даты не сохраняются как
Telegram-метаданные. original-date добавляет дату в текст. Выбор одного элемента альбома
переносит весь альбом, включая элементы вне границ отбора. Проверяй реальные targets в dry-run.
У settings отчёт applied показывает уже применённые настройки при частичной ошибке.

Типы download: `all,photo,video,document,voice,audio,video-note,sticker,gif`, список через запятую.
Файл назван с chat_id и message_id. manifest.json содержит file, chat_id, message_id,
media_type, media_id, размер и статус. Повторный запуск проверяет метаданные и размер
сохранённого файла и пропускает неизменившийся оригинал; overwrite скачивает заново.

```bash
~/devel/tgtoolkit/bin/dialog.py export --chat-id=-1001234567890 --output /absolute/path/dialog.md
~/devel/tgtoolkit/bin/dialog.py export --chat-id=-1001234567890 --export-format jsonl --output /absolute/path/dialog.jsonl
~/devel/tgtoolkit/bin/dialog.py export --chat-id=-1001234567890 --since 2026-10-01T00:00:00+04:00 --until 2026-10-15T00:00:00+04:00 --output /absolute/path/period.md
~/devel/tgtoolkit/bin/dialog.py unread --chat-id=-1001234567890 --include-muted --limit 50
~/devel/tgtoolkit/bin/dialog.py participants --channel-id 1234567890 --output /absolute/path/subscribers.json
~/devel/tgtoolkit/bin/dialog.py participants --chat-id=-1001234567890 --only-usernames
~/devel/tgtoolkit/bin/dialog.py invite --chat-id=-1001234567890 --user-ids 123456789 987654321 --dry-run
~/devel/tgtoolkit/bin/dialog.py invite --chat-id=-1001234567890 --users-file /absolute/path/missing.json --dry-run
~/devel/tgtoolkit/bin/dialog.py clean-service --chat-id=-1001234567890 --after-id 100 --before-id 300 --dry-run
~/devel/tgtoolkit/bin/dialog.py mark-read --chat-id=-1001234567890 --through-message-id 250 --dry-run
~/devel/tgtoolkit/bin/dialog.py transfer --chat-id=-1001234567890 --to-chat-id=-1009876543210 --mode forward --output /absolute/path/transfer-report.json --dry-run
~/devel/tgtoolkit/bin/dialog.py transfer --chat-id=-1001234567890 --to-chat-id=-1009876543210 --mode copy --original-date --dry-run
~/devel/tgtoolkit/bin/dialog.py download --chat-id=-1001234567890 --type voice,audio --output /absolute/path/audio
~/devel/tgtoolkit/bin/dialog.py download --chat-id=-1001234567890 --type photo,video --limit 100 --output /absolute/path/media --dry-run
~/devel/tgtoolkit/bin/dialog.py settings --chat-id=-1001234567890 --archived true --muted true --dry-run
```

## message.py — конкретное сообщение

У dump/download/react/pin нужен адресат и `--message-id`. Для transcribe вместо этой
пары можно передать локальный `--file`; сочетать file с Telegram-ID нельзя.

| Подкоманда | Функция | Дополнительные аргументы |
|---|---|---|
| `dump` | Полный Telegram JSON и диагностическая строка | Общий output; результат raw_tl_object/stringified |
| `download` | Оригинальное вложение конкретного сообщения | Обязательный output-каталог; `--album`, `--overwrite`, `--dry-run` |
| `transcribe` | Полный текст голосового/аудио/видео или локального файла | `--file` либо адресат/message-id; `--model`, `--language`, `--device`, `--compute-type`; output-файл текста |
| `react` | Установка или снятие реакции аккаунта | Один из `--emoji`, `--custom-emoji-id`, `--remove`; `--dry-run` |
| `pin` | Закрепление или открепление | `--unpin`; `--notify` включает уведомления при закреплении; `--dry-run` |

download --album сохраняет все доступные элементы альбома. transcribe временно скачивает
файл и удаляет временный каталог после работы. Результат — текст без обрезки на 4000 символов;
вывод transcribe не переключается в JSON через format. Значения модели/языка/устройства
по умолчанию берутся из toolkit.audio в config/app.yaml с local.yaml поверх.

```bash
~/devel/tgtoolkit/bin/message.py dump --chat-id=-1001234567890 --message-id 250 --output /absolute/path/message.json
~/devel/tgtoolkit/bin/message.py download --chat-id=-1001234567890 --message-id 250 --album --output /absolute/path/album
~/devel/tgtoolkit/bin/message.py transcribe --chat-id=-1001234567890 --message-id 250 --language ru --output /absolute/path/voice.txt
~/devel/tgtoolkit/bin/message.py transcribe --file /absolute/path/voice.ogg --model large-v3 --device cpu --output /absolute/path/voice.txt
~/devel/tgtoolkit/bin/message.py react --chat-id=-1001234567890 --message-id 250 --emoji 👍 --dry-run
~/devel/tgtoolkit/bin/message.py react --chat-id=-1001234567890 --message-id 250 --custom-emoji-id 123456789 --dry-run
~/devel/tgtoolkit/bin/message.py react --chat-id=-1001234567890 --message-id 250 --remove --dry-run
~/devel/tgtoolkit/bin/message.py pin --chat-id=-1001234567890 --message-id 250 --dry-run
~/devel/tgtoolkit/bin/message.py pin --chat-id=-1001234567890 --message-id 250 --unpin --dry-run
```

## send_msgs.py — отправка текста и файлов

Подкоманды нет. Для одиночного адресата — общие chat-id/channel-id/user-id/username.
Для массовой отправки — один из user-ids или usernames; массовые получатели должны быть
пользователями, а не группами/каналами. Эти варианты взаимоисключающие.

| Аргумент | Функция / ограничения |
|---|---|
| `"Текст" @one @two` | Старый позиционный вызов; не смешивать с новым интерфейсом |
| `--user-ids 1 2` / `--usernames @one @two` | Несколько пользователей |
| `--text` / `--text-file` | Один источник текста; file — UTF-8 |
| `--files /path/a /path/b` | Локальные файлы; без album отправляются по отдельности |
| `--caption` | Подпись файлов; не сочетать с text/text-file |
| `--album` | 2–10 фото/видео, несовместим с as-file/voice/video-note |
| `--as-file` | Отправка документами |
| `--voice` / `--video-note` | Один файл как голосовое или кружок; кружок без подписи |
| `--reply-to 250` | Ответ на сообщение в целевом диалоге |
| `--parse-mode plain/html/markdown` | plain по умолчанию |
| `--entities-file` | JSON formatting entities; только plain, offsets/lengths в UTF-16 |
| `--delay 3` | Неотрицательная пауза между отправками |
| `--dry-run` | План без отправки |

Текст — до 4096 единиц UTF-16, подпись — до 1024. Доступность голосовых, кружков,
custom emoji и групповой отправки зависит от допустимого файла и возможностей аккаунта.
Ошибки по адресатам возвращаются в items; сохранённые message_ids нельзя отправлять повторно
после частичного сбоя без проверки. Общий output подходит для отчёта отправки.

```bash
~/devel/tgtoolkit/bin/send_msgs.py "Текст" @user1 @user2 --delay 3 --dry-run
~/devel/tgtoolkit/bin/send_msgs.py --chat-id=-1001234567890 --text "Ответ" --reply-to 250 --dry-run
~/devel/tgtoolkit/bin/send_msgs.py --user-ids 123456789 987654321 --text-file /absolute/path/text.txt --dry-run
~/devel/tgtoolkit/bin/send_msgs.py --chat-id=-1001234567890 --files /absolute/path/a.jpg /absolute/path/b.jpg --album --caption "Фото" --dry-run
~/devel/tgtoolkit/bin/send_msgs.py --user-id 123456789 --files /absolute/path/document.pdf --as-file --dry-run
~/devel/tgtoolkit/bin/send_msgs.py --user-id 123456789 --files /absolute/path/voice.ogg --voice --dry-run
~/devel/tgtoolkit/bin/send_msgs.py --user-id 123456789 --files /absolute/path/video.mp4 --video-note --dry-run
~/devel/tgtoolkit/bin/send_msgs.py --username me --text-file /absolute/path/post.txt --entities-file /absolute/path/entities.json --dry-run
```

Пример entities.json для custom emoji в начале текста, где emoji занимает две единицы UTF-16:

```json
[{"_": "MessageEntityCustomEmoji", "offset": 0, "length": 2, "document_id": 123456789}]
```

## contacts.py — контакты и сравнение

| Подкоманда | Функция | Аргументы |
|---|---|---|
| `list` | Контакты; при with-dialog только имеющие диалог | `--with-dialog`, общий output; это не фильтр online |
| `compare` | Локальное сравнение контактов с участниками по ID | Обязательные `--contacts`, `--participants`; `--mode missing/common`; сеть не используется |
| `add` | Добавление контакта | Адресат-пользователь, обязательный `--first-name`, необязательные `--last-name`, `--phone`; `--dry-run` |
| `delete` | Удаление контакта | Адресат-пользователь; `--dry-run` |

compare и invite users-file принимают массивы числовых ID или объектов с user_id/telegram_id/id,
а также объекты contacts/participants/users/items с соответствующим массивом. Для compare
ID обязателен; invite также принимает объекты, содержащие только username.

```bash
~/devel/tgtoolkit/bin/contacts.py list --with-dialog --output /absolute/path/contacts.json
~/devel/tgtoolkit/bin/contacts.py compare --contacts /absolute/path/contacts.json --participants /absolute/path/subscribers.json --mode missing --output /absolute/path/missing.json
~/devel/tgtoolkit/bin/contacts.py compare --contacts /absolute/path/contacts.json --participants /absolute/path/subscribers.json --mode common
~/devel/tgtoolkit/bin/contacts.py add --user-id 123456789 --first-name Иван --last-name Иванов --dry-run
~/devel/tgtoolkit/bin/contacts.py delete --user-id 123456789 --dry-run
```

Типовой сценарий «найди контакты, которых нет среди подписчиков»: participants → contacts list →
contacts compare --mode missing. Получение списка отсутствующих не разрешает автоматически
приглашать этих пользователей: invite выполняется только по отдельному поручению человека.

## tgaccreds.py — credentials существующего аккаунта

Автономная интерактивная утилита: не импортирует config.py/tg_client, не читает конфиги,
настройки прокси или сохранённые сессии. Работает без папки config/.
Номер передаётся необязательным позиционным аргументом или запрашивается интерактивно.
api_id/api_hash передаются отдельными позиционными аргументами после телефона или запрашиваются интерактивно.
Код входа и пароль 2FA, если включён, вводятся интерактивно.
Не просить секреты в переписке. Утилита не регистрирует новые Telegram-аккаунты или приложения.

| Аргумент | Функция |
|---|---|
| `+79991234567` | Позиционный номер телефона; без него запрашивается интерактивно |
| `api_id` | Второй позиционный аргумент, положительное целое число; без него запрашивается |
| `api_hash` | Третий позиционный аргумент, 32 шестнадцатеричных символа; без него запрашивается скрыто |
| `--output /absolute/path/account.yaml` | Отдельный YAML; по умолчанию data/accounts/tgaccreds-USER_ID.yaml в репозитории |
| `--account alexkam` | Ключ аккаунта в tgaccs нового YAML; без него username или user_ID; не выбор существующего аккаунта |
| `--overwrite` | Полная замена указанного выходного файла, без чтения или слияния его содержимого |
| `--timeout 60` | Таймаут отдельного запроса, без ограничения времени ввода |
| `--qr` | Вход через QR-код в терминале, без запроса кода подтверждения |
| `--qr-timeout 180` | Общее время ожидания подтверждения QR; истёкшие QR обновляются автоматически |

Опции --new-app нет. api_id/api_hash получают в https://my.telegram.org/apps;
скрипт использует только данные, введённые в текущем запуске.
Код входа вводится открыто; пароль 2FA и запрашиваемый интерактивно hash — скрыто.
Логи в stderr показывают начало запроса кода и подтверждение Telegram со способом доставки.
При отсутствии кода пользователь может ввести `resend`: повторить запрос в той же сессии после
серверного timeout, только если Telegram вернул next_type. До двух повторов за запуск, без автоматических запросов.
Запасной способ и время ожидания показываются в логе; принудительной отправки SMS нет.
Если код не приходит и нет запасного способа, используйте --qr. Пользователь сканирует QR через
Telegram нужного аккаунта → Настройки → Устройства → Подключить устройство и подтверждает вход.
QR печатается в stderr; URL и токен не печатаются текстом. Не копируй QR в переписку или внешние сервисы.
Сканировать нужно аккаунтом с указанным номером: при несовпадении новая сессия отзывается, YAML не сохраняется.
Для QR-кода клиент получает обновления Telethon; для обычного входа они отключены. Нужен пакет qrcode.
stdout содержит интерактивные приглашения и путь к результату.
YAML содержит секцию tgaccs с ключом аккаунта и его api_id/api_hash/session_string; права файла — 0600.
Файл не применяется к рабочим настройкам toolkit/MCP автоматически.
Не направляй output на активный конфиг: это файл результата, а не операция настройки toolkit.

```bash
~/devel/tgtoolkit/bin/tgaccreds.py +79991234567
~/devel/tgtoolkit/bin/tgaccreds.py +79991234567 12345
~/devel/tgtoolkit/bin/tgaccreds.py +79991234567 12345 0123456789abcdef0123456789abcdef
~/devel/tgtoolkit/bin/tgaccreds.py +79991234567 --output /absolute/path/account.yaml
~/devel/tgtoolkit/bin/tgaccreds.py +79991234567 --qr
```

Авторизация требует живого кода/2FA пользователя. Полный сценарий проверяется на подставном
клиенте в изолированной папке без конфигов; это не проверка реального входа в произвольный аккаунт.

## Диагностика и достоверность проверки

- `--help` безопасен: не подключается к Telegram. Парсеры находятся в src/tg_cli.py.
- При неавторизованной рабочей сессии не переключай аккаунт автоматически. Для явного запроса новой авторизации используй tgaccreds.py.
- Read-only запрос после FloodWait можно повторить после указанной паузы; ограниченная выборка не полная.
- В реальном аккаунте проверены список 50 диалогов, полный Markdown-экспорт одного диалога
  (267 сообщений), скачивание одного фото и его пропуск при повторе, сохранение состояния прочтения.
  Остальные действия покрыты офлайн-проверками; не выдавай это за проверку записи в реальном аккаунте.
- Экспорты, снимки контактов и файлы сохраняй в выбранном пользователем абсолютном каталоге
  или в data/ toolkit, если назначения не было; этот каталог исключён из Git.
