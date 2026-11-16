"""MCP-интерфейс к общим операциям Telegram toolkit."""

import argparse
import asyncio
import io
import json

from mcp import types
from mcp.server import Server
from mcp.server.stdio import stdio_server
from telethon import errors

import tg_cli
import tg_data
import tg_service


DESCRIPTIONS = {
    'chats_list': 'Получить актуальные диалоги аккаунта с фильтрами.',
    'chats_clean_empty': 'Удалить пустые диалоги с уведомлениями о регистрации.',
    'chats_create': 'Создать супергруппу или канал.',
    'dialog_export': 'Экспортировать историю диалога в локальный файл.',
    'dialog_unread': 'Получить непрочитанные сообщения без отметки о прочтении.',
    'dialog_participants': 'Получить участников диалога или подписчиков канала.',
    'dialog_invite': 'Пригласить пользователей в диалог.',
    'dialog_clean_service': 'Удалить служебные сообщения из диалога.',
    'dialog_mark_read': 'Отметить сообщения диалога прочитанными.',
    'dialog_transfer': 'Перенести историю между диалогами пересылкой или копированием.',
    'dialog_download': 'Скачать вложения диалога в локальный каталог.',
    'dialog_settings': 'Изменить архивирование или уведомления диалога.',
    'message_dump': 'Получить полный диагностический дамп сообщения.',
    'message_download': 'Скачать вложение сообщения или альбом.',
    'message_transcribe': 'Расшифровать локальный файл или аудио/видео из сообщения.',
    'message_react': 'Добавить или удалить реакцию сообщения.',
    'message_pin': 'Закрепить или открепить сообщение.',
    'message_click': 'Нажать callback-кнопку бота по точному названию в указанном сообщении.',
    'contacts_list': 'Получить контакты аккаунта.',
    'contacts_compare': 'Сравнить локальные файлы контактов и участников.',
    'contacts_add': 'Добавить контакт.',
    'contacts_delete': 'Удалить контакт.',
    'send_msgs': 'Отправить текст, файлы, альбом или голосовое выбранным получателям.',
}


def commands():
    result = {}
    for script in ('chats', 'dialog', 'message', 'contacts', 'send_msgs'):
        parser = tg_cli.make_parser(script)
        if script == 'send_msgs':
            result[script] = (script, None, parser)
            continue
        subparsers = next(action for action in parser._actions if isinstance(action, argparse._SubParsersAction))
        for action, subparser in subparsers.choices.items():
            result[f'{script}_{action.replace("-", "_")}'] = (script, action, subparser)
    return result


def input_schema(parser):
    properties = {}
    required = []
    for action in parser._actions:
        if not action.option_strings or action.dest == 'help':
            continue
        if isinstance(action, argparse._StoreTrueAction):
            schema = {'type': 'boolean'}
        else:
            item = {'type': 'integer' if action.type in (int, tg_cli.positive) else
                    'number' if action.type == tg_cli.seconds else
                    'boolean' if action.type == tg_cli.boolean else 'string'}
            if action.choices:
                item['enum'] = list(action.choices)
            schema = {'type': 'array', 'items': item, 'minItems': 1} if action.nargs == '+' else item
        if action.help and action.help != argparse.SUPPRESS:
            schema['description'] = action.help
        else:
            schema['description'] = f'Параметр CLI {action.option_strings[-1]}; см. справку соответствующей команды.'
        if action.default is not None and isinstance(action.default, (str, int, float, bool)):
            schema['default'] = action.default
        properties[action.dest] = schema
        if action.required:
            required.append(action.dest)
    schema = {'type': 'object', 'properties': properties, 'additionalProperties': False}
    if required:
        schema['required'] = required
    return schema


def arguments_for_cli(action, parser, values):
    argv = [action] if action else []
    known = {item.dest: item for item in parser._actions if item.option_strings and item.dest != 'help'}
    for key, value in values.items():
        if key not in known:
            raise ValueError(f'Неизвестный параметр: {key}')
        item = known[key]
        option = next(option for option in item.option_strings if option.startswith('--'))
        if isinstance(item, argparse._StoreTrueAction):
            if value:
                argv.append(option)
        elif item.nargs == '+':
            argv.append(option)
            argv.extend(str(entry) for entry in value)
        else:
            rendered = str(value).lower() if isinstance(value, bool) else str(value)
            argv.append(f'{option}={rendered}')
    return argv


server = Server('telegram-toolkit', instructions=(
    'Операции работают с личным аккаунтом. Изменения выполняйте только по явному поручению пользователя. '
    'Пути файлов должны быть абсолютными. Ошибку записи не повторяйте вслепую: она могла частично выполниться.'
))
default_account = None


@server.list_tools()
async def list_tools():
    return [types.Tool(name=name, inputSchema=input_schema(parser),
                       description=DESCRIPTIONS[name] + ' Параметры и ограничения совпадают с CLI-командой.')
            for name, (_, _, parser) in commands().items()]


@server.call_tool()
async def call_tool(name, arguments):
    available = commands()
    if name not in available:
        raise ValueError(f'Неизвестная операция: {name}')
    script, action, subparser = available[name]
    arguments = dict(arguments)
    if default_account is not None:
        arguments.setdefault('account', default_account)
    argv = arguments_for_cli(action, subparser, arguments)
    try:
        args = tg_cli.make_parser(script).parse_args(argv)
    except SystemExit as exc:
        raise ValueError('Некорректные или несовместимые параметры операции') from exc
    tg_service.validate(script, args)
    try:
        result = await tg_service.execute(script, args)
    except errors.FloodWaitError as exc:
        raise RuntimeError(json.dumps({'error': 'FloodWait', 'retry_after': exc.seconds})) from exc
    tg_cli.output(script, args, result, stream=io.StringIO())
    return [types.TextContent(type='text', text=json.dumps(tg_data.serialize(result), ensure_ascii=False))]


async def serve():
    async with stdio_server() as (read_stream, write_stream):
        await server.run(read_stream, write_stream, server.create_initialization_options())


def main():
    global default_account
    parser = argparse.ArgumentParser(description='MCP-сервер Telegram toolkit')
    parser.add_argument('--account', help='Аккаунт по умолчанию; отдельный вызов MCP может его переопределить')
    default_account = parser.parse_args().account
    if default_account is not None:
        import config
        try:
            config.telegram_account(default_account)
        except ValueError as exc:
            parser.error(str(exc))
    asyncio.run(serve())
