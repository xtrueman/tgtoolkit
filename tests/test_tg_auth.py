"""Авторизация и сохранение credentials без обращения к Telegram."""

import asyncio
import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import omegaconf
import pytest
from telethon import errors, types

import tg_auth

APP = dict(api_id=12345, api_hash='a' * 32)
CREDS = dict(APP, session_string='test-session')


def login_client():
    client = AsyncMock()
    client.session.save = lambda: 'test-session'
    client.send_code_request.return_value = SimpleNamespace(phone_code_hash='code-hash')
    client.sign_in.return_value = types.User(42)
    client.is_user_authorized.return_value = True
    return client


def prompt_answers(monkeypatch, codes):
    values = iter(codes)
    monkeypatch.setattr(tg_auth.getpass, 'getpass', lambda prompt: next(values))


def test_login_uses_fresh_session_and_saves_private_yaml(monkeypatch, tmp_path, capsys):
    client = login_client()
    factory = []

    def build(credentials):
        factory.append(credentials)
        return client

    output = tmp_path / 'account.yaml'
    args = tg_auth.make_parser().parse_args(['--output', str(output)])
    monkeypatch.setattr(tg_auth, 'build_client', build)
    monkeypatch.setattr('builtins.input', lambda prompt: '+1 (234) 567-8901')
    prompt_answers(monkeypatch, ['12345'])
    saved = asyncio.run(tg_auth.authorize(args, APP))
    assert saved == output
    assert factory == [APP]
    client.send_code_request.assert_awaited_once_with('+12345678901')
    client.sign_in.assert_awaited_once_with(phone='+12345678901', code='12345', phone_code_hash='code-hash')
    client.disconnect.assert_awaited_once()
    assert omegaconf.OmegaConf.to_container(omegaconf.OmegaConf.load(output)) == dict(tgaccreds=CREDS)
    assert output.stat().st_mode & 0o777 == 0o600
    captured = capsys.readouterr()
    assert 'test-session' not in captured.out + captured.err
    assert APP['api_hash'] not in captured.out + captured.err


def test_login_handles_2fa(monkeypatch):
    client = login_client()
    client.sign_in.side_effect = [errors.SessionPasswordNeededError(request=None), types.User(42)]
    prompt_answers(monkeypatch, ['12345', 'secret-password'])
    user = asyncio.run(tg_auth.sign_in(client, '+12345678901', 1))
    assert user.id == 42
    assert client.sign_in.await_args.kwargs == dict(password='secret-password')


@pytest.mark.parametrize('phone', ['+12345678901', '+1 (234) 567-8901'])
def test_positional_phone_skips_interactive_phone_prompt(monkeypatch, tmp_path, phone):
    client = login_client()
    args = tg_auth.make_parser().parse_args([phone, '--output', str(tmp_path / 'account.yaml')])
    monkeypatch.setattr(tg_auth, 'build_client', lambda *args, **kwargs: client)
    monkeypatch.setattr('builtins.input', lambda prompt: pytest.fail('Phone should not be requested'))
    prompt_answers(monkeypatch, ['12345'])
    asyncio.run(tg_auth.authorize(args, APP))
    client.send_code_request.assert_awaited_once_with('+12345678901')


@pytest.mark.parametrize('phone', ['79991234567', '+abc', '+123'])
def test_invalid_positional_phone_is_rejected_before_login(phone):
    with pytest.raises(SystemExit) as error:
        tg_auth.make_parser().parse_args([phone])
    assert error.value.code == 2


def test_invalid_code_retries_without_sending_new_code(monkeypatch):
    client = login_client()
    client.sign_in.side_effect = [errors.PhoneCodeInvalidError(request=None), types.User(42)]
    prompt_answers(monkeypatch, ['11111', '22222'])
    assert asyncio.run(tg_auth.sign_in(client, '+12345678901', 1)).id == 42
    client.send_code_request.assert_awaited_once()
    assert client.sign_in.await_count == 2


def test_invalid_password_stops_after_three_attempts(monkeypatch):
    client = login_client()
    client.sign_in.side_effect = [errors.SessionPasswordNeededError(request=None)] + [
        errors.PasswordHashInvalidError(request=None) for _ in range(3)]
    prompt_answers(monkeypatch, ['12345', 'wrong1', 'wrong2', 'wrong3'])
    with pytest.raises(ValueError, match='2FA'):
        asyncio.run(tg_auth.sign_in(client, '+12345678901', 1))
    assert client.sign_in.await_count == 4


def test_unregistered_account_never_signs_up(monkeypatch):
    client = login_client()
    client.sign_in.side_effect = errors.PhoneNumberUnoccupiedError(request=None)
    prompt_answers(monkeypatch, ['12345'])
    with pytest.raises(errors.PhoneNumberUnoccupiedError):
        asyncio.run(tg_auth.sign_in(client, '+12345678901', 1))
    client.sign_up.assert_not_awaited()


def test_flood_wait_disconnects_without_saving(monkeypatch, tmp_path):
    client = login_client()
    client.send_code_request.side_effect = errors.FloodWaitError(request=None, capture=10)
    args = tg_auth.make_parser().parse_args(['--output', str(tmp_path / 'account.yaml')])
    monkeypatch.setattr(tg_auth, 'build_client', lambda *args, **kwargs: client)
    monkeypatch.setattr('builtins.input', lambda prompt: '+12345678901')
    with pytest.raises(errors.FloodWaitError):
        asyncio.run(tg_auth.authorize(args, APP))
    client.disconnect.assert_awaited_once()
    assert not args.output.exists()
    client.send_code_request.assert_awaited_once()


def test_new_session_does_not_reuse_configured_string(monkeypatch):
    received = []
    sessions = []

    def new_session(*args):
        sessions.append(args)
        return object()

    monkeypatch.setattr(tg_auth, 'StringSession', new_session)
    monkeypatch.setattr(tg_auth, 'TelegramClient', lambda *args, **kwargs: received.append(args))
    tg_auth.build_client(APP)
    assert sessions == [()]
    assert received[0][1:] == (APP['api_id'], APP['api_hash'])


def test_save_refuses_overwrite_and_writes_only_credentials(tmp_path):
    output = tmp_path / 'account.yaml'
    output.write_text('logging: invalid-for-config\ndb: old\n')
    original = output.read_bytes()
    with pytest.raises(FileExistsError):
        tg_auth.save_credentials(output, CREDS)
    assert output.read_bytes() == original
    tg_auth.save_credentials(output, CREDS, overwrite=True)
    result = omegaconf.OmegaConf.to_container(omegaconf.OmegaConf.load(output))
    assert result == dict(tgaccreds=CREDS)
    assert output.stat().st_mode & 0o777 == 0o600


def test_save_refuses_symlink(tmp_path):
    target = tmp_path / 'target.yaml'
    target.write_text('{}')
    link = tmp_path / 'link.yaml'
    link.symlink_to(target)
    with pytest.raises(ValueError, match='ссылкой'):
        tg_auth.save_credentials(link, CREDS, overwrite=True)
    assert target.read_text() == '{}'


def test_auth_refuses_existing_output_before_prompting(tmp_path):
    output = tmp_path / 'existing.yaml'
    output.write_text('{}')
    with pytest.raises(FileExistsError):
        tg_auth.check_output(output, False)


def test_default_output_does_not_replace_previous_account(monkeypatch, tmp_path):
    monkeypatch.setattr(tg_auth, '__file__', str(tmp_path / 'src' / 'tg_auth.py'))
    output = tmp_path / 'data' / 'accounts' / 'tgaccreds-42.yaml'
    output.parent.mkdir(parents=True)
    output.write_text('previous')
    assert tg_auth.default_output(42) == output.with_name('tgaccreds-42-1.yaml')


def test_app_credentials_prompt_for_missing_arguments(monkeypatch):
    monkeypatch.setattr('builtins.input', lambda prompt: '6789')
    prompt_answers(monkeypatch, ['b' * 32])
    assert tg_auth.app_credentials() == dict(api_id=6789, api_hash='b' * 32)
    with pytest.raises(SystemExit):
        tg_auth.make_parser().parse_args(['--new-app'])


@pytest.mark.parametrize('arguments', [
    ['0'], ['-1'], ['invalid'], ['12345', 'invalid-private-hash'], ['12345', 'a' * 31],
])
def test_invalid_api_arguments_are_rejected_before_login(arguments, capsys):
    with pytest.raises(SystemExit) as error:
        tg_auth.make_parser().parse_args(['+12345678901', *arguments])
    assert error.value.code == 2
    assert 'invalid-private-hash' not in capsys.readouterr().err


@pytest.mark.parametrize('api_arguments', [[], ['12345'], ['12345', 'a' * 32]])
def test_complete_cli_works_without_any_project_config(tmp_path, api_arguments):
    root = Path(__file__).resolve().parents[1]
    (tmp_path / 'bin').mkdir()
    (tmp_path / 'src').mkdir()
    shutil.copy(root / 'bin' / 'tgaccreds.py', tmp_path / 'bin' / 'tgaccreds.py')
    shutil.copy(root / 'src' / 'tg_auth.py', tmp_path / 'src' / 'tg_auth.py')
    output = tmp_path / 'credentials.yaml'
    runner = tmp_path / 'run_auth.py'
    runner.write_text('''import asyncio
import builtins
import runpy
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

root = Path(__file__).parent
sys.path.insert(0, str(root / 'src'))
original_import = builtins.__import__

def guarded_import(name, globals=None, locals=None, fromlist=(), level=0):
    if level == 0 and name in ('config', 'tg_client'):
        raise AssertionError('Authentication must not import application configuration')
    return original_import(name, globals, locals, fromlist, level)

builtins.__import__ = guarded_import
import tg_auth
from telethon import types

client = AsyncMock()
client.session.save = lambda: 'isolated-test-session'
client.send_code_request.return_value = SimpleNamespace(phone_code_hash='hash')
client.sign_in.return_value = types.User(42)
client.is_user_authorized.return_value = True
calls = []

def build(session, api_id, api_hash, **options):
    assert session.save() == ''
    assert api_id == 12345 and api_hash == 'a' * 32
    assert 'proxy' not in options
    calls.append(1)
    return client

tg_auth.TelegramClient = build
api_arguments = API_ARGUMENTS

def read_api_id(prompt):
    assert not api_arguments, 'Provided API ID must not be requested'
    return '12345'

builtins.input = read_api_id
secrets = iter(['12345'] if len(api_arguments) == 2 else ['a' * 32, '12345'])
tg_auth.getpass.getpass = lambda prompt: next(secrets)
sys.stdin = SimpleNamespace(isatty=lambda: True)
sys.argv = ['tgaccreds.py', '+12345678901', *api_arguments, '--output', str(root / 'credentials.yaml')]
try:
    runpy.run_path(str(root / 'bin' / 'tgaccreds.py'), run_name='__main__')
except SystemExit as exc:
    assert exc.code == 0
assert calls == [1]
client.disconnect.assert_awaited_once()
'''.replace('API_ARGUMENTS', repr(api_arguments)))
    result = subprocess.run([sys.executable, str(runner)], cwd=tmp_path, capture_output=True, text=True, timeout=20)
    assert result.returncode == 0, result.stderr
    saved = omegaconf.OmegaConf.to_container(omegaconf.OmegaConf.load(output))
    assert saved == dict(tgaccreds=dict(APP, session_string='isolated-test-session'))
    assert not (tmp_path / 'config').exists()
    assert APP['api_hash'] not in result.stdout + result.stderr
    assert 'isolated-test-session' not in result.stdout + result.stderr
