"""Запуск локального MCP-сервера и вызов его инструментов по stdio."""

import argparse
import asyncio
import json
import sys
from datetime import timedelta
from pathlib import Path


async def invoke(name, arguments, timeout):
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    server = Path(__file__).resolve().parents[1] / 'bin' / 'mcp_server.py'
    params = StdioServerParameters(command=sys.executable, args=[str(server)], cwd=str(server.parent.parent))
    attempted = False
    try:
        async with stdio_client(params) as (read_stream, write_stream):
            async with ClientSession(read_stream, write_stream) as session:
                async with asyncio.timeout(15):
                    await session.initialize()
                    available = await session.list_tools()
                if name is None:
                    return 0, [tool.model_dump(exclude_none=True, by_alias=True) for tool in available.tools]
                if name not in {tool.name for tool in available.tools}:
                    raise ValueError(f'Инструмент {name} отсутствует на сервере')
                attempted = True
                result = await session.call_tool(name, arguments, read_timeout_seconds=timedelta(seconds=timeout))
                return (1 if result.isError else 0), result.model_dump(exclude_none=True, by_alias=True)
    except Exception as exc:
        return (1 if attempted else 2), {'error': str(exc), 'phase': 'call' if attempted else 'startup'}


def main():
    parser = argparse.ArgumentParser(description='Запуск MCP-сервера и вызов его инструмента')
    parser.add_argument('tool', nargs='?', help='Имя инструмента; без него выводится список инструментов')
    parser.add_argument('arguments', nargs='?', default='{}', help='JSON-объект с параметрами')
    parser.add_argument('--timeout', type=float, default=600)
    parser.add_argument('--account', help='Имя Telegram-аккаунта')
    args = parser.parse_args()
    try:
        values = json.loads(args.arguments)
        if not isinstance(values, dict) or args.timeout <= 0:
            raise ValueError('Нужен JSON-объект и положительный timeout')
        if args.account is not None:
            if 'account' in values and values['account'] != args.account:
                raise ValueError('Аккаунты в --account и JSON не совпадают')
            values['account'] = args.account
    except ValueError as exc:
        parser.error(str(exc))
    try:
        status, result = asyncio.run(invoke(args.tool, values, args.timeout))
    except ImportError as exc:
        status, result = 2, {'error': str(exc), 'phase': 'startup'}
    sys.stdout.write(json.dumps(result, ensure_ascii=False, indent=2) + '\n')
    return status
