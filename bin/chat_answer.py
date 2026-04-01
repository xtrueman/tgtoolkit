"""
Отладочный скрипт: задать вопрос по архиву чата из командной строки.

Использование:
  python bin/chat_answer.py --username myfamily "Что решили по поводу бюджета?"
  python bin/chat_answer.py --username myfamily --period "последний месяц" "Кто чаще всего писал?"
"""

import argparse
import asyncio
import re
import sys

sys.path.insert(0, "src")

import logsetup  # noqa: E402
import db_chats  # noqa: E402
import query_engine  # noqa: E402

logsetup.setup_logger(script_name="chat_answer")

parser = argparse.ArgumentParser(description="Задать вопрос по архиву Telegram-чата")
parser.add_argument("--username", required=True, help="Алиас чата (из chat_add.py)")
parser.add_argument("--period", default=None, help="Период поиска (по умолчанию — из планировщика)")
parser.add_argument("question", nargs="+", help="Вопрос к архиву чата")
args = parser.parse_args()

chat = db_chats.chat_get_by_username(args.username)
if not chat:
    print(f"Чат '{args.username}' не найден. Используй bin/chats_list.py для просмотра доступных чатов.")
    sys.exit(1)

question       = " ".join(args.question)
default_period = args.period or query_engine.DEFAULT_PERIOD_TEXT


def _strip_html(text: str) -> str:
    return re.sub(r"<[^>]+>", "", text)


async def main() -> None:
    print(f"Чат:    {args.username} (chat_id={chat['chat_id']})")
    print(f"Период: {default_period}")
    print(f"Вопрос: {question}")
    print("-" * 60)
    answer = await query_engine.run_query(chat["chat_id"], question, default_period=default_period)
    print(_strip_html(answer))


asyncio.run(main())
