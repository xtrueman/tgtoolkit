"""
Вспомогательные функции для работы с Telegram-сообщениями (python-telegram-bot).

- extract_post_text_markdown: текст с markdown-форматированием или описание типа медиа
- extract_media_type: тип медиавложения
- is_service_message: проверка сервисного сообщения
"""


def extract_post_text_markdown(message) -> str | None:
    """
    Извлекает текст сообщения с сохранением markdown-форматирования.
    Для медиа без текста возвращает описание типа контента.
    Для пустых сообщений без значимого содержания — None.
    """
    # Текст или подпись с форматированием
    text = message.text_markdown_v2 or message.caption_markdown_v2
    if text:
        return text

    # Fallback: описание типа медиа / спецконтента
    if message.photo:
        return "MEDIA: photo"
    if message.video:
        return "MEDIA: video"
    if message.audio:
        return "MEDIA: audio"
    if message.document:
        return message.document.file_name or "MEDIA: document"
    if message.voice:
        return "MEDIA: voice"
    if message.video_note:
        return "MEDIA: video_note"
    if message.sticker:
        return "MEDIA: sticker"
    if message.poll:
        poll = message.poll
        options = ', '.join(opt.text for opt in poll.options)
        return f"POLL: {poll.question}\nOptions: {options}"
    if message.giveaway:
        g = message.giveaway
        date_str = g.winners_selection_date.strftime('%Y-%m-%d')
        prize = g.prize_description or (
            f"{g.premium_subscription_month_count} months Telegram Premium"
            if g.premium_subscription_month_count else "unknown prize"
        )
        channels = ', '.join(c.title or c.username or str(c.id) for c in g.chats)
        return (
            f"GIVEAWAY: {g.winner_count} winners, prize: {prize}, "
            f"date: {date_str}, channels: {channels}"
        )
    if message.giveaway_winners:
        return f"GIVEAWAY WINNERS: {message.giveaway_winners.winner_count} winners"
    if message.giveaway_completed:
        gc = message.giveaway_completed
        unclaimed = f", unclaimed: {gc.unclaimed_prize_count}" if gc.unclaimed_prize_count else ""
        return f"GIVEAWAY COMPLETED: {gc.winner_count} winners{unclaimed}"
    if message.story:
        chat = message.story.chat
        chat_ref = f"@{chat.username}" if chat.username else (chat.title or str(chat.id))
        return f"STORY: from {chat_ref}"

    return None


def extract_media_type(message) -> str | None:
    """Определяет тип медиавложения в сообщении."""
    if getattr(message, "photo", None):
        return "photo"
    if getattr(message, "video", None):
        return "video"
    if getattr(message, "audio", None):
        return "audio"
    if getattr(message, "document", None):
        return "document"
    if getattr(message, "voice", None):
        return "voice"
    if getattr(message, "video_note", None):
        return "video_note"
    if getattr(message, "sticker", None):
        return "sticker"
    if getattr(message, "poll", None):
        return "poll"
    if getattr(message, "giveaway", None):
        return "giveaway"
    if getattr(message, "giveaway_winners", None):
        return "giveaway_winners"
    if getattr(message, "giveaway_completed", None):
        return "giveaway_completed"
    if getattr(message, "story", None):
        return "story"
    return None


def is_service_message(message) -> bool:
    """Проверяет, является ли сообщение сервисным (не пользовательский контент)."""
    return bool(
        message.new_chat_members
        or message.left_chat_member
        or message.new_chat_title
        or message.new_chat_photo
        or message.delete_chat_photo
        or message.group_chat_created
        or message.supergroup_chat_created
        or message.channel_chat_created
        or message.migrate_to_chat_id
        or message.migrate_from_chat_id
        or message.pinned_message
        or message.invoice
        or message.successful_payment
        or message.connected_website
        or message.passport_data
        or message.proximity_alert_triggered
        or message.forum_topic_created
        or message.forum_topic_edited
        or message.forum_topic_closed
        or message.forum_topic_reopened
        or message.video_chat_scheduled
        or message.video_chat_started
        or message.video_chat_ended
        or message.video_chat_participants_invited
    )
