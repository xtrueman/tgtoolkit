"""Дамп, вложения, расшифровка, реакции и закрепление сообщения."""

import tempfile
from pathlib import Path

from telethon import functions, types

import audio_decode
import tg_client
import tg_data
import tg_media
import tg_utils


async def transcribe(path, args):
    text = await audio_decode.async_transcribe_audio_file(
        str(path), args.model, args.language or None, args.device, args.compute_type)
    return dict(text=text)


async def run(client, args):
    peer = await tg_client.target(client, args)
    message = await client.get_messages(peer, ids=args.message_id)
    if message is None or message.chat_id != tg_data.chat_id(peer):
        raise ValueError('Сообщение не найдено в указанном диалоге')
    if args.action == 'dump':
        return dict(raw_tl_object=tg_data.serialize(message), stringified=message.stringify())
    if args.action == 'click':
        markup = message.reply_markup
        rows = getattr(markup, 'rows', [])
        buttons = [button for row in rows for button in row.buttons if button.text == args.button]
        if len(buttons) != 1 or not isinstance(buttons[0], types.KeyboardButtonCallback):
            raise ValueError('Нужна одна callback-кнопка с точным названием в указанном сообщении')
        result = dict(chat_id=message.chat_id, message_id=message.id, button=args.button, dry_run=args.dry_run)
        if not args.dry_run:
            answer = await client(functions.messages.GetBotCallbackAnswerRequest(
                peer=peer, msg_id=message.id, data=buttons[0].data))
            result['answer'] = tg_data.serialize(answer)
        return result
    if args.action == 'download':
        messages = await tg_media.album_messages(client, peer, message) if args.album else [message]
        if not any(tg_utils.detect_media_type(item) in tg_media.FILE_TYPES for item in messages):
            raise ValueError('У сообщения нет скачиваемого вложения')
        return await tg_media.download(client, tg_media.from_list(messages), args.output, args.overwrite, args.dry_run)
    if args.action == 'transcribe':
        if tg_utils.detect_media_type(message) not in ('voice', 'audio', 'video', 'video_note'):
            raise ValueError('Сообщение не содержит аудио или видео')
        with tempfile.TemporaryDirectory(prefix='telegram-audio-') as directory:
            result = await tg_media.download(client, tg_media.from_list([message]), directory)
            if result['failed']:
                raise ValueError('Не удалось скачать аудио')
            return await transcribe(Path(directory) / result['items'][0]['file'], args)
    result = dict(chat_id=message.chat_id, message_id=message.id, action=args.action, dry_run=args.dry_run)
    if args.action == 'react':
        result.update(emoji=args.emoji, custom_emoji_id=args.custom_emoji_id, remove=args.remove)
    else:
        result.update(unpin=args.unpin, notify=args.notify)
    if not args.dry_run:
        if args.action == 'react':
            reactions = [] if args.remove else [types.ReactionCustomEmoji(args.custom_emoji_id) if args.custom_emoji_id
                                                else types.ReactionEmoji(args.emoji)]
            await client(functions.messages.SendReactionRequest(peer=peer, msg_id=message.id, reaction=reactions))
        elif args.unpin:
            await client.unpin_message(peer, message.id)
        else:
            await client.pin_message(peer, message.id, notify=args.notify)
    return result
