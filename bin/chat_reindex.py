#!/usr/bin/env python3
"""
Генерация эмбеддингов для сообщений чата и сохранение в message_embeddings.

Обрабатывает только сообщения, у которых ещё нет эмбеддинга (инкрементально).
Запускай после chat_import.py или периодически для добора новых сообщений.

Использование:
  PYTHONPATH=src bin/chat_reindex.py --username xPRMcore2core
  PYTHONPATH=src bin/chat_reindex.py --username xPRMcore2core --batch-size 128
  PYTHONPATH=src bin/chat_reindex.py --username xPRMcore2core --reindex-all
"""

import argparse
import sys
import time
sys.path.insert(0, "src")

from loguru import logger

import db_chats
import db_embeddings
import embeddings as emb
import logsetup
import pgconn
from config import cfg

logsetup.setup_logger("chat_reindex")

parser = argparse.ArgumentParser(description="Generate and store message embeddings")
parser.add_argument("--username",    required=True, help="Chat alias as registered in DB")
parser.add_argument("--batch-size",  default=cfg.ai.embeddings.batch_size, type=int,
                    help=f"Messages per batch (default: {cfg.ai.embeddings.batch_size})")
parser.add_argument("--reindex-all", action="store_true",
                    help="Re-generate embeddings for all messages, not just missing ones")
args = parser.parse_args()

chat = db_chats.chat_get_by_username(args.username)
if not chat:
    logger.error(f"Chat '{args.username}' not found. Register it first with chat_add.py")
    sys.exit(1)

chat_id = chat["chat_id"]
logger.info(f"Chat: {chat['title']!r} ({chat_id})")

if args.reindex_all:
    logger.info("--reindex-all: wiping existing embeddings for this chat")
    pgconn.update("DELETE FROM message_embeddings WHERE chat_id = %s", (chat_id,))

total_missing = db_embeddings.embeddings_missing_count(chat_id)
already_done  = db_embeddings.embeddings_count(chat_id)
logger.info(f"Embeddings: done={already_done}, to index={total_missing}")

if total_missing == 0:
    logger.info("Nothing to do.")
    sys.exit(0)

provider = cfg.ai.embeddings.provider
warmup_label = f"model {cfg.ai.embeddings.model!r}" if provider == "local" else f"API {cfg.ai.embeddings.api_url}"
logger.info(f"Warming up embeddings ({provider}): {warmup_label}")
warmup_start = time.monotonic()
emb.warmup()
logger.info(f"Ready in {time.monotonic() - warmup_start:.1f}s, starting indexing...")

batch_size = args.batch_size
processed  = 0
t_start    = time.monotonic()
t_batch    = t_start

while True:
    rows = db_embeddings.embeddings_missing(chat_id, batch_size=batch_size)
    if not rows:
        break

    texts   = [r["text"] for r in rows]
    msg_ids = [r["message_id"] for r in rows]
    vectors = emb.embed_texts(texts)

    db_embeddings.embeddings_upsert_batch(chat_id, list(zip(msg_ids, vectors)))

    processed   += len(rows)
    elapsed      = time.monotonic() - t_start
    batch_sec    = time.monotonic() - t_batch
    batch_speed  = len(rows) / batch_sec if batch_sec > 0 else 0
    overall_speed = processed / elapsed if elapsed > 0 else 0
    pct          = processed / total_missing * 100

    eta_sec = (total_missing - processed) / overall_speed if overall_speed > 0 else 0
    eta_str = f"{int(eta_sec // 60)}m{int(eta_sec % 60):02d}s" if eta_sec > 0 else "?"

    logger.info(
        f"  [{pct:5.1f}%] {processed}/{total_missing}  "
        f"batch={batch_speed:.0f} msg/s  avg={overall_speed:.0f} msg/s  ETA={eta_str}"
    )
    t_batch = time.monotonic()

total_sec   = time.monotonic() - t_start
avg_speed   = processed / total_sec if total_sec > 0 else 0
done        = db_embeddings.embeddings_count(chat_id)

logger.info(
    f"Done. indexed={processed}, total_sec={total_sec:.1f}, avg={avg_speed:.1f} msg/s, "
    f"total in DB={done}"
)
print(
    f"\n=== Reindex complete ===\n"
    f"  Indexed : {processed} messages\n"
    f"  Time    : {total_sec:.1f}s\n"
    f"  Speed   : {avg_speed:.1f} msg/s\n"
    f"  Total in DB: {done}"
)
