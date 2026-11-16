"""Проверки Telegram toolkit без подключения к аккаунту."""

import asyncio
import json
import subprocess
import sys
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from telethon import errors, functions, types

import audio_decode
import config
import tg_auth
import tg_chats
import tg_cli
import tg_client
import tg_contacts
import tg_data
import tg_dialog
import tg_media
import tg_mcp
import tg_mcp_client
import tg_message
import tg_send
import tg_utils

PEER = types.InputPeerChannel(99, 123)
DATE = datetime(2026, 10, 14, tzinfo=timezone.utc)


def parsed(script, *arguments):
    args = tg_cli.make_parser(script).parse_args(arguments)
    tg_cli.validate(script, args)
    return args


def message(mid, text='Текст', grouped_id=None, voice=False, action=None, outgoing=False, channel_id=99):
    media = None
    if voice or grouped_id:
        attributes = [types.DocumentAttributeAudio(duration=1, voice=True)] if voice else []
        document = types.Document(id=mid, access_hash=1, file_reference=b'', date=DATE,
                                  mime_type='audio/ogg' if voice else 'application/pdf', size=4, dc_id=1,
                                  attributes=attributes)
        media = types.MessageMediaDocument(document=document)
    return types.Message(id=mid, peer_id=types.PeerChannel(channel_id), date=DATE, message=text,
                         grouped_id=grouped_id, media=media, action=action, out=outgoing)


def fake_client(messages=()):
    client = AsyncMock()

    def get_input_entity(value):
        return value if isinstance(value, (types.InputPeerUser, types.InputPeerChannel)) else PEER
    client.get_input_entity.side_effect = get_input_entity

    async def no_dialogs():
        for dialog in ():
            yield dialog
    client.iter_dialogs = no_dialogs

    def iter_messages(entity, **kwargs):
        async def rows():
            values = sorted(messages, key=lambda item: item.id, reverse=not kwargs.get('reverse', False))
            count = 0
            for item in values:
                if kwargs.get('min_id', 0) and item.id <= kwargs['min_id']:
                    continue
                if kwargs.get('max_id', 0) and item.id >= kwargs['max_id']:
                    continue
                if kwargs.get('offset_id', 0) and item.id >= kwargs['offset_id']:
                    continue
                yield item
                count += 1
                if kwargs.get('limit') and count >= kwargs['limit']:
                    break
        return rows()

    client.iter_messages = iter_messages
    client.get_messages.side_effect = lambda peer, ids=None, limit=None: next(
        (item for item in messages if item.id == ids), None) if ids is not None else list(messages)[:limit]
    return client


@pytest.mark.parametrize('script,arguments', [
    ('dialog', ['download', '--channel-id', '99', '--type', 'voice,audio', '--output', '/tmp/out']),
    ('message', ['react', '--chat-id=-1000000000099', '--message-id', '10', '--remove', '--dry-run']),
    ('contacts', ['add', '--user-id', '42', '--first-name', 'Имя', '--dry-run']),
    ('send_msgs', ['Текст', '@user1', '@user2', '--delay', '0']),
])
def test_cli_valid_interfaces(script, arguments):
    parsed(script, *arguments)


@pytest.mark.parametrize('script,arguments', [
    ('dialog', ['settings', '--channel-id', '99']),
    ('dialog', ['download', '--channel-id', '99', '--type', 'unknown', '--output', '/tmp/out']),
    ('send_msgs', ['--user-id', '42', '--text', 'x' * 4097]),
    ('message', ['transcribe', '--user-id', '42']),
    ('dialog', ['transfer', '--channel-id', '99', '--to-chat-id', '2', '--original-date']),
])
def test_invalid_arguments_before_connection(script, arguments):
    with pytest.raises(ValueError):
        parsed(script, *arguments)


@pytest.mark.parametrize('arguments', [
    ['react', '--user-id', '42', '--channel-id', '99', '--message-id', '1', '--emoji', '👍'],
    ['react', '--user-id', '42', '--message-id', '1', '--emoji', '👍', '--remove'],
])
def test_cli_exclusive_arguments(arguments):
    with pytest.raises(SystemExit) as error:
        tg_cli.make_parser('message').parse_args(arguments)
    assert error.value.code == 2


def test_id_resolution_and_access_hash():
    client = fake_client()
    peer = asyncio.run(tg_client.resolve(client, 123, kind='channel', access_hash=7))
    assert peer == types.InputPeerChannel(123, 7)
    client.get_input_entity.assert_not_awaited()
    asyncio.run(tg_client.resolve(client, 99, kind='channel'))
    client.get_input_entity.assert_awaited_once_with(-1000000000099)


def test_unknown_id_does_not_change_entity_type():
    client = fake_client()
    client.get_input_entity.side_effect = ValueError('not cached')

    async def dialogs():
        yield SimpleNamespace(id=-1000000000099, input_entity=PEER)
    client.iter_dialogs = dialogs
    with pytest.raises(ValueError):
        asyncio.run(tg_client.resolve(client, -99))


def test_shared_proxy_with_auth(monkeypatch):
    monkeypatch.setitem(config.cfg, 'tgaccreds', dict(api_id=1, api_hash='test', session_string='test'))
    monkeypatch.setitem(config.cfg, 'proxy', dict(enabled=True, type='socks5', url='socks5://name:p%40ss@localhost:1080'))
    captured = {}
    monkeypatch.setattr(tg_client, 'StringSession', lambda value: value)
    monkeypatch.setattr(tg_client, 'TelegramClient', lambda *args, **kwargs: captured.update(kwargs))
    tg_client.build_client()
    assert captured['proxy']['password'] == 'p@ss'
    assert captured['proxy']['proxy_type'] == 'socks5'
    assert captured['flood_sleep_threshold'] == 0


def test_unauthorized_session_disconnects(monkeypatch):
    client = fake_client()
    client.is_user_authorized.return_value = False
    monkeypatch.setattr(tg_client, 'build_client', lambda: client)

    async def run():
        async with tg_client.session(1):
            raise AssertionError('Should not enter session')
    with pytest.raises(RuntimeError):
        asyncio.run(run())
    client.disconnect.assert_awaited_once()


def test_contacts_compare_mixed_json_formats(tmp_path):
    contacts = tmp_path / 'contacts.json'
    participants = tmp_path / 'participants.json'
    contacts.write_text(json.dumps({'contacts': [{'telegram_id': 1}, {'user_id': 2}]}))
    participants.write_text(json.dumps({'participants': [{'id': 2}, 3]}))
    args = parsed('contacts', 'compare', '--contacts', str(contacts), '--participants', str(participants))
    assert asyncio.run(tg_cli.execute('contacts', args)) == {'contacts': [{'telegram_id': 1}]}


def test_native_voice_is_not_generic_document():
    assert tg_utils.detect_media_type(message(1, voice=True)) == 'voice'


def test_download_history_excludes_webpage_previews(monkeypatch):
    preview = SimpleNamespace(id=1, media=types.MessageMediaWebPage(webpage=types.WebPageEmpty(id=1)), photo=True)
    voice = message(2, voice=True)

    async def history(*args):
        for item in (preview, voice):
            yield item

    async def collect(kind):
        args = SimpleNamespace(type=kind)
        return [item.id async for item in tg_media.selected_history(None, None, args)]

    monkeypatch.setattr(tg_data, 'iter_history', history)
    assert asyncio.run(collect('all')) == [2]
    assert asyncio.run(collect('photo,voice')) == [2]


def test_download_atomic_skip_and_modified_media(tmp_path):
    msg = message(1, voice=True)
    client = fake_client([msg])

    async def save(message, file, progress_callback):
        Path(file).write_bytes(b'data')
        return file
    client.download_media.side_effect = save

    def run():
        return asyncio.run(tg_media.download(client, tg_media.from_list([msg]), tmp_path))
    first = run()
    assert first['items'][0]['status'] == 'saved'
    assert run()['items'][0]['status'] == 'skipped'
    assert client.download_media.await_count == 1
    msg.media.document.id = 500
    assert run()['items'][0]['status'] == 'saved'
    assert client.download_media.await_count == 2
    assert not list(tmp_path.glob('*.part'))
    assert json.loads((tmp_path / 'manifest.json').read_text())[0]['media_id'] == 500


def test_download_failure_keeps_old_original(tmp_path):
    msg = message(1, voice=True)
    target = tmp_path / tg_media.file_name(msg)
    target.write_bytes(b'old')
    client = fake_client()
    client.download_media.side_effect = ValueError('No file')
    result = asyncio.run(tg_media.download(client, tg_media.from_list([msg]), tmp_path, overwrite=True))
    assert result['failed'] == 1
    assert target.read_bytes() == b'old'
    assert not list(tmp_path.glob('*.part'))


def test_download_dry_run_does_not_create_directory(tmp_path):
    directory = tmp_path / 'absent'
    client = fake_client()
    result = asyncio.run(tg_media.download(client, tg_media.from_list([message(1, voice=True)]), directory, dry_run=True))
    assert result['items'][0]['status'] == 'planned'
    assert not directory.exists()
    client.download_media.assert_not_awaited()


def test_album_does_not_assume_consecutive_ids():
    items = [message(1), message(100, grouped_id=7), message(1000, grouped_id=7), message(2000)]
    client = fake_client(items)
    result = asyncio.run(tg_media.album_messages(client, PEER, items[1]))
    assert [item.id for item in result] == [100, 1000]


def test_empty_dialog_checks_history_beyond_20_messages():
    placeholders = [message(mid, action=types.MessageActionContactSignUp()) for mid in range(2, 30)]
    client = fake_client([message(1, 'Важная история'), *placeholders])
    dialog = SimpleNamespace(entity=types.User(42))
    assert not asyncio.run(tg_chats.empty_signup_dialog(client, dialog))
    client.delete_dialog.assert_not_awaited()


def test_unread_uses_read_boundary_and_excludes_outgoing():
    items = [message(1), message(3, outgoing=True), message(10)]
    client = fake_client(items)
    client.return_value = SimpleNamespace(dialogs=[SimpleNamespace(read_inbox_max_id=2, notify_settings=None)])
    args = parsed('dialog', 'unread', '--channel-id', '99')
    result = asyncio.run(tg_dialog.unread(client, PEER, args))
    assert [item['message_id'] for item in result['messages']] == [10]
    client.send_read_acknowledge.assert_not_awaited()


def test_transfer_keeps_album_and_does_not_skip_messages():
    items = [message(1), message(2, grouped_id=7), message(3, grouped_id=7), message(4)]
    client = fake_client(items)
    client.get_input_entity.return_value = types.InputPeerChannel(100, 1)
    client.get_input_entity.side_effect = None
    next_id = 50

    async def forward(destination, ids, from_peer):
        nonlocal next_id
        next_id += len(ids)
        return [SimpleNamespace(id=next_id - index) for index in range(len(ids))]
    client.forward_messages.side_effect = forward
    args = parsed('dialog', 'transfer', '--channel-id', '99', '--to-chat-id=-1000000000100', '--delay', '0')
    result = asyncio.run(tg_dialog.transfer(client, PEER, args))
    assert [item['source_message_ids'] for item in result['items']] == [[1], [2, 3], [4]]
    assert result['failed'] == 0


def test_transfer_selection_expands_full_album():
    items = [message(2, grouped_id=7), message(100, grouped_id=7)]
    client = fake_client(items)
    client.get_input_entity.side_effect = None
    client.get_input_entity.return_value = types.InputPeerChannel(100, 1)
    args = parsed('dialog', 'transfer', '--channel-id', '99', '--to-chat-id=-1000000000100',
                  '--after-id', '2', '--dry-run')
    result = asyncio.run(tg_dialog.transfer(client, PEER, args))
    assert result['items'][0]['source_message_ids'] == [2, 100]
    client.forward_messages.assert_not_awaited()


def test_copy_preserves_entities_with_date_prefix():
    msg = message(1, '🌍Привет')
    msg.entities = [types.MessageEntityBold(2, 6)]
    text, entities = tg_dialog.copy_text(msg, True)
    assert text.endswith('🌍Привет')
    assert entities[0].offset == len(text[:-6].encode('utf-16-le')) // 2
    assert msg.entities[0].offset == 2


def test_custom_emoji_utf16_boundaries(tmp_path):
    path = tmp_path / 'entities.json'
    path.write_text(json.dumps([dict(_='MessageEntityCustomEmoji', offset=0, length=2, document_id=123)]))
    assert len(tg_send.read_entities(path, '👍Текст')) == 1
    path.write_text(json.dumps([dict(_='MessageEntityCustomEmoji', offset=1, length=1, document_id=123)]))
    with pytest.raises(ValueError):
        tg_send.read_entities(path, '👍Текст')


def test_send_flood_reports_partial_result():
    args = parsed('send_msgs', '--user-ids', '1', '2', '3', '--text', 'Текст', '--delay', '0')
    client = fake_client()
    client.get_input_entity.side_effect = lambda value: types.InputPeerUser(value.user_id, 1)
    client.send_message.side_effect = [SimpleNamespace(id=10), errors.FloodWaitError(request=None, capture=30)]
    result = asyncio.run(tg_send.run(client, args))
    assert result['items'][0]['message_ids'] == [10]
    assert result['items'][1]['retry_after'] == 30
    assert result['skipped'] == 1
    assert client.send_message.await_count == 2


def test_send_dry_run_preserves_legacy_interface():
    args = parsed('send_msgs', 'Текст', '@user1', '--dry-run')
    client = fake_client()
    client.get_input_entity.side_effect = None
    client.get_input_entity.return_value = types.InputPeerUser(42, 1)
    result = asyncio.run(tg_send.run(client, args))
    assert result['items'][0]['text'] == 'Текст'
    client.send_message.assert_not_awaited()


def test_invite_detects_missing_invitees():
    args = parsed('dialog', 'invite', '--channel-id', '99', '--user-ids', '42', '--delay', '0')
    client = fake_client()
    client.get_input_entity.side_effect = None
    client.get_input_entity.return_value = types.InputPeerUser(42, 1)
    client.return_value = SimpleNamespace(missing_invitees=[types.MissingInvitee(42)])
    result = asyncio.run(tg_dialog.invite(client, PEER, args))
    assert result['failed'] == 1


@pytest.mark.parametrize('script,arguments,handler', [
    ('message', ['react', '--channel-id', '99', '--message-id', '1', '--emoji', '👍', '--dry-run'], tg_message.run),
    ('message', ['pin', '--channel-id', '99', '--message-id', '1', '--dry-run'], tg_message.run),
    ('dialog', ['mark-read', '--channel-id', '99', '--through-message-id', '1', '--dry-run'], tg_dialog.run),
    ('dialog', ['clean-service', '--channel-id', '99', '--dry-run'], tg_dialog.run),
    ('dialog', ['settings', '--channel-id', '99', '--muted', 'true', '--dry-run'], tg_dialog.run),
])
def test_dry_run_never_mutates(script, arguments, handler):
    client = fake_client([message(1)])
    args = parsed(script, *arguments)
    result = asyncio.run(handler(client, args))
    assert result['dry_run']
    client.assert_not_awaited()
    client.pin_message.assert_not_awaited()
    client.send_read_acknowledge.assert_not_awaited()
    client.delete_messages.assert_not_awaited()
    client.edit_folder.assert_not_awaited()


def test_wrong_chat_message_rejected():
    args = parsed('message', 'dump', '--channel-id', '99', '--message-id', '1')
    msg = message(1, channel_id=123)
    client = fake_client([msg])
    with pytest.raises(ValueError):
        asyncio.run(tg_message.run(client, args))


def test_callback_button_requires_exact_unique_callback_and_supports_dry_run():
    msg = message(1)
    msg.reply_markup = types.ReplyInlineMarkup(rows=[types.KeyboardButtonRow(buttons=[
        types.KeyboardButtonCallback(text='Далее', data=b'next'),
        types.KeyboardButtonUrl(text='Ссылка', url='https://example.com'),
    ])])
    client = fake_client([msg])
    dry = parsed('message', 'click', '--channel-id', '99', '--message-id', '1', '--button', 'Далее', '--dry-run')
    result = asyncio.run(tg_message.run(client, dry))
    assert result['button'] == 'Далее' and result['dry_run']
    client.assert_not_awaited()
    url = parsed('message', 'click', '--channel-id', '99', '--message-id', '1', '--button', 'Ссылка')
    with pytest.raises(ValueError):
        asyncio.run(tg_message.run(client, url))
    msg.reply_markup.rows[0].buttons.append(types.KeyboardButtonCallback(text='Далее', data=b'other'))
    with pytest.raises(ValueError):
        asyncio.run(tg_message.run(client, dry))


def test_callback_button_sends_message_bound_payload():
    msg = message(1)
    msg.reply_markup = types.ReplyInlineMarkup(rows=[types.KeyboardButtonRow(buttons=[
        types.KeyboardButtonCallback(text='Далее', data=b'next'),
    ])])
    client = fake_client([msg])
    client.return_value = types.messages.BotCallbackAnswer(cache_time=0, message='Готово')
    args = parsed('message', 'click', '--channel-id', '99', '--message-id', '1', '--button', 'Далее')
    result = asyncio.run(tg_message.run(client, args))
    request = client.await_args.args[0]
    assert isinstance(request, functions.messages.GetBotCallbackAnswerRequest)
    assert request.peer == PEER and request.msg_id == 1 and request.data == b'next'
    assert result['answer']['message'] == 'Готово'


def test_transcribe_local_needs_no_telegram(monkeypatch, tmp_path):
    path = tmp_path / 'audio.ogg'
    path.write_bytes(b'audio')
    args = parsed('message', 'transcribe', '--file', str(path))
    decoder = AsyncMock(return_value='x' * 10000)
    monkeypatch.setattr(audio_decode, 'async_transcribe_audio_file', decoder)
    result = asyncio.run(tg_cli.execute('message', args))
    assert len(result['text']) == 10000


def test_actual_react_and_archive_requests():
    client = fake_client([message(1)])
    react = parsed('message', 'react', '--channel-id', '99', '--message-id', '1', '--emoji', '👍')
    asyncio.run(tg_message.run(client, react))
    assert isinstance(client.await_args.args[0], functions.messages.SendReactionRequest)
    assert client.await_args.args[0].reaction == [types.ReactionEmoji('👍')]
    args = parsed('dialog', 'settings', '--channel-id', '99', '--archived', 'true', '--muted', 'false')
    asyncio.run(tg_dialog.run(client, args))
    client.edit_folder.assert_awaited_once_with(PEER, folder=1)
    assert isinstance(client.await_args.args[0], functions.account.UpdateNotifySettingsRequest)


def test_saved_messages_resolves_real_user_id():
    client = fake_client()
    client.get_me.return_value = types.InputPeerUser(42, 7)
    result = asyncio.run(tg_client.resolve(client, 'me'))
    assert tg_data.chat_id(result) == 42
    client.get_me.assert_awaited_once_with(input_peer=True)


def test_resolve_rejects_display_name():
    client = fake_client()
    with pytest.raises(ValueError):
        asyncio.run(tg_client.resolve(client, 'Рабочий чат'))
    client.get_input_entity.assert_not_awaited()


def test_contact_add_uses_input_user():
    client = fake_client()
    client.get_input_entity.side_effect = None
    client.get_input_entity.return_value = types.InputPeerUser(42, 7)
    args = parsed('contacts', 'add', '--user-id', '42', '--first-name', 'Иван')
    result = asyncio.run(tg_contacts.run(client, args))
    assert result['user_id'] == 42
    request = client.await_args.args[0]
    assert isinstance(request, functions.contacts.AddContactRequest)
    assert request.id == types.InputUser(42, 7)


def test_settings_reports_partial_failure():
    client = fake_client()
    client.side_effect = errors.FloodWaitError(request=None, capture=20)
    args = parsed('dialog', 'settings', '--channel-id', '99', '--archived', 'true', '--muted', 'true')
    result = asyncio.run(tg_dialog.settings(client, PEER, args))
    assert result['applied'] == ['archived']
    assert result['failed'] == 1
    assert result['retry_after'] == 20


def test_clean_service_reports_completed_batches():
    client = fake_client([message(mid, action=types.MessageActionContactSignUp()) for mid in range(1, 102)])
    client.delete_messages.side_effect = [None, errors.FloodWaitError(request=None, capture=20)]
    args = parsed('dialog', 'clean-service', '--channel-id', '99')
    result = asyncio.run(tg_dialog.clean_service(client, PEER, args))
    assert result['deleted'] == 100
    assert result['failed'] == 1
    assert len(result['message_ids']) == 101


def test_session_timeout_disconnects(monkeypatch):
    client = fake_client()
    client.is_user_authorized.return_value = True
    monkeypatch.setattr(tg_client, 'build_client', lambda: client)

    async def operation():
        async with tg_client.session(0.01):
            await asyncio.sleep(1)
    with pytest.raises(TimeoutError):
        asyncio.run(operation())
    client.disconnect.assert_awaited_once()


def test_transcriber_does_not_truncate_text(monkeypatch, tmp_path):
    path = tmp_path / 'audio.ogg'
    path.write_bytes(b'audio')
    model = SimpleNamespace(transcribe=lambda *args, **kwargs: ([SimpleNamespace(text='x' * 10000)], {}))
    monkeypatch.setattr(audio_decode, '_get_model', lambda *args: model)
    assert len(audio_decode.transcribe_audio_file(str(path), 'test', device='cpu')) == 10000


def test_jsonl_export_includes_media_metadata(tmp_path):
    client = fake_client([message(1, voice=True)])
    output = tmp_path / 'nested' / 'dialog.jsonl'
    args = parsed('dialog', 'export', '--channel-id', '99', '--export-format', 'jsonl', '--output', str(output))
    result = asyncio.run(tg_dialog.run(client, args))
    record = json.loads(output.read_text())
    assert record['media']['document']['id'] == 1
    assert result['messages'] == 1


def test_readme_examples_match_parsers():
    import shlex
    root = Path(__file__).resolve().parents[1]
    count = 0
    for line in (root / 'README.md').read_text().splitlines():
        if line.startswith('bin/'):
            words = shlex.split(line)
            script = Path(words[0]).stem
            parser = tg_auth.make_parser() if script == 'tgaccreds' else tg_cli.make_parser(script)
            parser.parse_args(words[1:])
            count += 1
    assert count >= 20


def test_credentials_defaults_load_without_legacy_sections(monkeypatch, tmp_path):
    (tmp_path / 'app.yaml').write_text('logging:\n  loglevel: info\n')
    (tmp_path / 'tgaccreds.yaml').write_text('tgaccreds:\n  api_id: "!!!"\n  api_hash: "!!!"\n  session_string: "!!!"\n')
    credentials = dict(api_id=12345, api_hash='a' * 32, session_string='test-session')
    (tmp_path / 'local.yaml').write_text(json.dumps({'tgaccreds': credentials}))
    monkeypatch.setattr(config, 'config_dir', tmp_path)
    result = config.load_std_configs()
    assert result.tgaccreds.session_string == 'test-session'
    assert 'telegram' not in result
    assert 'db' not in result


def test_default_account_follows_local_config_order(monkeypatch, tmp_path):
    (tmp_path / 'tgaccreds.yaml').write_text('tgaccreds:\n  api_id: "!!!"\n')
    (tmp_path / 'local.yaml').write_text(json.dumps({
        'other': dict(name='other', api_id=2), 'tgaccreds': dict(name='first', api_id=1),
    }))
    monkeypatch.setattr(config, 'config_dir', tmp_path)
    monkeypatch.setattr(config, 'cfg', config.load_std_configs())
    assert config.telegram_account()['name'] == 'other'


def test_account_selection_and_validation(monkeypatch):
    first = dict(name='first', api_id=1, api_hash='first-hash', session_string='first-session')
    second = dict(name='second', api_id=2, api_hash='second-hash', session_string='second-session')
    monkeypatch.setattr(config, 'cfg', dict(tgaccreds=first, another=second, proxy={}))
    assert config.telegram_account() is first
    assert config.telegram_account('second') is second
    with pytest.raises(ValueError, match='Неизвестный Telegram-аккаунт'):
        config.telegram_account('missing')
    monkeypatch.setitem(config.cfg, 'another', dict(second, name='first'))
    with pytest.raises(ValueError, match='Повторяющееся имя'):
        config.telegram_account('first')


def test_account_passes_to_client_and_session(monkeypatch):
    first = dict(name='first', api_id=1, api_hash='first-hash', session_string='first-session')
    second = dict(name='second', api_id=2, api_hash='second-hash', session_string='second-session')
    monkeypatch.setattr(config, 'cfg', dict(tgaccreds=first, other=second, proxy={}))
    monkeypatch.setattr(tg_client, 'StringSession', lambda value: value)
    monkeypatch.setattr(tg_client, 'TelegramClient', lambda *args, **kwargs: args)
    assert tg_client.build_client() == ('first-session', 1, 'first-hash')
    assert tg_client.build_client('second') == ('second-session', 2, 'second-hash')


@pytest.mark.parametrize('script,arguments', [
    ('chats', ['list']),
    ('dialog', ['unread', '--username', 'example']),
    ('message', ['dump', '--username', 'example', '--message-id', '1']),
    ('contacts', ['list']),
    ('send_msgs', ['--username', 'example', '--text', 'test']),
])
def test_all_cli_account_options(script, arguments):
    assert tg_cli.make_parser(script).parse_args(arguments + ['--account', 'second']).account == 'second'
    if script != 'send_msgs':
        assert tg_cli.make_parser(script).parse_args(['--account', 'first'] + arguments).account == 'first'


def test_mcp_account_is_per_call(monkeypatch):
    monkeypatch.setattr(config, 'cfg', dict(
        tgaccreds=dict(name='first', api_id=1), another=dict(name='second', api_id=2)))
    execute = AsyncMock(return_value={'dialogs': []})
    monkeypatch.setattr(tg_mcp.tg_service, 'execute', execute)
    monkeypatch.setattr(tg_mcp, 'default_account', 'first')
    assert 'account' in tg_mcp.input_schema(tg_mcp.commands()['chats_list'][2])['properties']
    asyncio.run(tg_mcp.call_tool('chats_list', {'account': 'second'}))
    assert execute.await_args.args[1].account == 'second'
    asyncio.run(tg_mcp.call_tool('chats_list', {}))
    assert execute.await_args.args[1].account == 'first'


def test_parallel_operations_use_independent_accounts(monkeypatch):
    @asynccontextmanager
    async def session(timeout, account):
        await asyncio.sleep(0)
        yield account

    async def run(client, args):
        await asyncio.sleep(0)
        return client

    monkeypatch.setattr(tg_client, 'session', session)
    monkeypatch.setattr(tg_chats, 'run', run)

    async def execute():
        return await asyncio.gather(*(
            tg_cli.execute('chats', SimpleNamespace(action='list', timeout=1, account=name))
            for name in ('first', 'second')
        ))

    assert asyncio.run(execute()) == ['first', 'second']


def test_mcp_exposes_each_noninteractive_cli_action():
    commands = tg_mcp.commands()
    assert set(commands) == set(tg_mcp.DESCRIPTIONS)
    for script in ('chats', 'dialog', 'message', 'contacts'):
        parser = tg_cli.make_parser(script)
        actions = next(item.choices for item in parser._actions if hasattr(item, 'choices') and isinstance(item.choices, dict))
        assert {f"{script}_{action.replace('-', '_')}" for action in actions} <= set(commands)
    assert 'send_msgs' in commands


def test_mcp_dispatch_uses_shared_service_and_preserves_output(monkeypatch, tmp_path):
    execute = AsyncMock(return_value={'items': [{'id': 1}], 'failed': 0, 'skipped': 0})
    monkeypatch.setattr(tg_mcp.tg_service, 'execute', execute)
    output = tmp_path / 'result.json'
    content = asyncio.run(tg_mcp.call_tool('message_download', {
        'chat_id': -1000000000099, 'message_id': 1, 'output': str(output), 'dry_run': True,
    }))
    assert json.loads(content[0].text)['items'] == [{'id': 1}]
    script, args = execute.await_args.args
    assert script == 'message'
    assert (args.chat_id, args.message_id, args.dry_run, args.output) == (-1000000000099, 1, True, str(output))
    assert not output.exists()


def test_mcp_validates_arguments_before_shared_execution(monkeypatch):
    execute = AsyncMock()
    monkeypatch.setattr(tg_mcp.tg_service, 'execute', execute)
    with pytest.raises(ValueError):
        asyncio.run(tg_mcp.call_tool('message_react', {
            'user_id': 42, 'message_id': 1, 'emoji': '👍', 'remove': True,
        }))
    execute.assert_not_awaited()


def test_mcp_client_runs_stdio_server_and_compares_files(tmp_path):
    contacts = tmp_path / 'contacts.json'
    participants = tmp_path / 'participants.json'
    output = tmp_path / 'result.json'
    contacts.write_text(json.dumps({'contacts': [{'id': 1}, {'id': 2}]}))
    participants.write_text(json.dumps({'participants': [{'id': 2}]}))
    client = Path(__file__).resolve().parents[1] / 'bin' / 'mcp_client.py'
    parameters = {'contacts': str(contacts), 'participants': str(participants), 'output': str(output)}
    result = subprocess.run([sys.executable, str(client), 'contacts_compare', json.dumps(parameters)],
                            capture_output=True, text=True, check=True, timeout=30)
    response = json.loads(result.stdout)
    assert not response['isError']
    assert json.loads(response['content'][0]['text']) == {'contacts': [{'id': 1}]}
    assert json.loads(output.read_text()) == {'contacts': [{'id': 1}]}


def test_mcp_client_reports_startup_failure_without_attempt(monkeypatch):
    monkeypatch.setattr(tg_mcp_client.sys, 'executable', '/nonexistent/telegram-toolkit-python')
    status, result = asyncio.run(tg_mcp_client.invoke('chats_list', {}, 10))
    assert status == 2
    assert result['phase'] == 'startup'


def test_mcp_client_reports_tool_error_without_startup_fallback():
    client = Path(__file__).resolve().parents[1] / 'bin' / 'mcp_client.py'
    parameters = {'user_id': 42, 'message_id': 1, 'emoji': '👍', 'remove': True}
    result = subprocess.run([sys.executable, str(client), 'message_react', json.dumps(parameters)],
                            capture_output=True, text=True, timeout=30)
    assert result.returncode == 1
    assert json.loads(result.stdout)['isError']
