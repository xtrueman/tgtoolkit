#!/usr/bin/env python3
"""
Генерация эмбеддингов для сообщений чата и сохранение в message_embeddings.

Обрабатывает только сообщения, у которых ещё нет эмбеддинга (инкрементально).
Запускай после chat_import.py или периодически для добора новых сообщений.

Использование:
  PYTHONPATH=src bin/chat_reindex.py
  PYTHONPATH=src bin/chat_reindex.py --username xPRMcore2core
  PYTHONPATH=src bin/chat_reindex.py --username xPRMcore2core --batch-size 128
  PYTHONPATH=src bin/chat_reindex.py --username xPRMcore2core --reindex-all
"""

import argparse
import sys
import time
from typing import Any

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
parser.add_argument("--username",    required=False, help="Chat alias as registered in DB")
parser.add_argument("--batch-size",  default=cfg.ai.embeddings.batch_size, type=int,
                    help=f"Messages per batch (default: {cfg.ai.embeddings.batch_size})")
parser.add_argument("--reindex-all", action="store_true",
                    help="Re-generate embeddings for all messages, not just missing ones")
args = parser.parse_args()

if args.username:
    selected_chat = db_chats.chat_get_by_username(args.username)
    if not selected_chat:
        logger.error(f"Chat '{args.username}' not found. Register it first with chat_add.py")
        sys.exit(1)
    chats = [selected_chat]
else:
    chats = db_chats.chats_list()
    if not chats:
        logger.info("No registered chats found.")
        sys.exit(0)


def _process_chat(chat: dict[str, Any], *, batch_size: int, reindex_all: bool) -> tuple[int, float, int]:
    chat_id = chat["chat_id"]
    chat_title = chat.get("title") or str(chat_id)
    chat_alias = chat.get("username") or "—"

    logger.info(f"Chat: {chat_title!r} ({chat_id}), username={chat_alias!r}")

    if reindex_all:
        logger.info("--reindex-all: wiping existing embeddings for this chat")
        pgconn.update("DELETE FROM message_embeddings WHERE chat_id = %s", (chat_id,))

    total_missing = db_embeddings.embeddings_missing_count(chat_id)
    already_done = db_embeddings.embeddings_count(chat_id)
    logger.info(f"Embeddings: done={already_done}, to index={total_missing}")

    if total_missing == 0:
        return 0, 0.0, already_done

    processed = 0
    t_start = time.monotonic()
    t_batch = t_start

    while True:
        rows = db_embeddings.embeddings_missing(chat_id, batch_size=batch_size)
        if not rows:
            break

        texts = [r["text"] for r in rows]
        msg_ids = [r["message_id"] for r in rows]
        vectors = emb.embed_texts(texts)

        db_embeddings.embeddings_upsert_batch(chat_id, list(zip(msg_ids, vectors)))

        processed += len(rows)
        elapsed = time.monotonic() - t_start
        batch_sec = time.monotonic() - t_batch
        batch_speed = len(rows) / batch_sec if batch_sec > 0 else 0.0
        overall_speed = processed / elapsed if elapsed > 0 else 0.0
        pct = processed / total_missing * 100

        eta_sec = (total_missing - processed) / overall_speed if overall_speed > 0 else 0
        eta_str = f"{int(eta_sec // 60)}m{int(eta_sec % 60):02d}s" if eta_sec > 0 else "?"

        logger.info(
            f"  [{pct:5.1f}%] {processed}/{total_missing}  "
            f"batch={batch_speed:.0f} msg/s  avg={overall_speed:.0f} msg/s  ETA={eta_str}"
        )
        t_batch = time.monotonic()

    total_sec = time.monotonic() - t_start
    done = db_embeddings.embeddings_count(chat_id)
    return processed, total_sec, done


need_warmup = False
for chat in chats:
    chat_id = chat["chat_id"]
    if args.reindex_all:
        need_warmup = True
        break
    coverage = db_embeddings.embeddings_coverage(chat_id)
    total_text_messages = coverage["total_messages"]
    embedded_messages = coverage["embedded_messages"]
    missing = total_text_messages - embedded_messages
    logger.info(
        f"Coverage before: chat_id={chat_id}, total_text_messages={total_text_messages}, "
        f"embedded={embedded_messages}, missing={missing}"
    )
    if missing > 0:
        need_warmup = True

if not need_warmup:
    total_text_messages = 0
    total_embedded_messages = 0
    for chat in chats:
        coverage = db_embeddings.embeddings_coverage(chat["chat_id"])
        total_text_messages += coverage["total_messages"]
        total_embedded_messages += coverage["embedded_messages"]
    if total_text_messages == total_embedded_messages:
        logger.info(
            "Embeddings are complete for all registered chats: "
            f"{total_embedded_messages}/{total_text_messages}"
        )
    else:
        logger.warning(
            "Potential mismatch: embedded < total text messages. Re-run with --reindex-all "
            f"if counts are not moving: {total_embedded_messages}/{total_text_messages}"
        )
    logger.info("Nothing to do.")
    sys.exit(0)

provider = cfg.ai.embeddings.provider
warmup_label = f"model {cfg.ai.embeddings.model!r}" if provider == "local" else f"API {cfg.ai.embeddings.api_url}"
logger.info(f"Warming up embeddings ({provider}): {warmup_label}")
warmup_start = time.monotonic()
emb.warmup()
logger.info(f"Ready in {time.monotonic() - warmup_start:.1f}s, starting indexing...")

batch_size = args.batch_size
total_indexed = 0
total_time = 0.0

for chat in chats:
    indexed, sec, done = _process_chat(chat, batch_size=batch_size, reindex_all=args.reindex_all)
    total_indexed += indexed
    total_time += sec
    if indexed == 0:
        logger.info("Done for chat: nothing new indexed.")
    else:
        avg_speed = indexed / sec if sec > 0 else 0.0
        logger.info(
            f"Done for chat. indexed={indexed}, total_sec={sec:.1f}, avg={avg_speed:.1f} msg/s, total in DB={done}"
        )

failed_chats: list[tuple[int, int, int]] = []
for chat in chats:
    chat_id = chat["chat_id"]
    coverage = db_embeddings.embeddings_coverage(chat_id)
    total_text_messages = coverage["total_messages"]
    embedded_messages = coverage["embedded_messages"]
    missing = total_text_messages - embedded_messages
    if missing > 0:
        failed_chats.append((chat_id, total_text_messages, missing))
        logger.warning(
            f"Coverage check after reindex: chat_id={chat_id}, "
            f"embedded={embedded_messages}, total_text_messages={total_text_messages}, missing={missing}"
        )

avg_total_speed = total_indexed / total_time if total_time > 0 else 0.0
print(
    f"\n=== Reindex complete ===\n"
    f"  Chats   : {len(chats)}\n"
    f"  Indexed : {total_indexed} messages\n"
    f"  Time    : {total_time:.1f}s\n"
    f"  Speed   : {avg_total_speed:.1f} msg/s"
)

if failed_chats:
    logger.error(
        "Embedding coverage is incomplete after indexing. Re-run with --reindex-all if needed. "
        f"Chats with misses: {failed_chats}"
    )
