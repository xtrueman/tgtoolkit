# Embedding-сервис `cointegrated/LaBSE-en-ru` на `neuroserver`

**Статус: ✓ работает.** Endpoint: `http://neuroserver:8001`

---

## Почему не vLLM / TEI

vLLM 0.18.0 не поддерживает `BertForPreTraining` архитектуру как embedding endpoint.
Hugging Face TEI не подходит: модель использует SentencePiece-токенайзер (нет `tokenizer.json`), а TEI его требует.

---

## Рабочее решение: sentence-transformers + FastAPI (Docker)

Кастомный Docker-образ `labse-server` на базе `python:3.11-slim`:
файлы сборки: `/home/neuroserver01/labse-server/` (`Dockerfile`, `server.py`).

Стек: PyTorch 2.5.1+cu121, sentence-transformers 5.3.0, FastAPI + uvicorn.

### Endpoint

- **URL**: `http://neuroserver:8001`
- **Модель**: `cointegrated/LaBSE-en-ru`
- **Device**: CUDA, RTX 3090
- **`--restart unless-stopped`** — стартует автоматически при ребуте сервера

Перезапустить контейнер (если пал):
```bash
docker run --gpus all -d --name labse-server --restart unless-stopped \
  -p 8001:80 \
  -v /home/neuroserver01/.cache/huggingface:/root/.cache/huggingface \
  labse-server
```

### Пример запроса

Запрос:
```bash
curl http://neuroserver:8001/v1/embeddings \
  -H 'Content-Type: application/json' \
  -d '{"input": ["кот сидит на диване"]}'
```

Ответ:
```json
{
  "object": "list",
  "data": [
    {
      "object": "embedding",
      "index": 0,
      "embedding": [-0.011874, -0.032086, -0.028124, -0.024862, -0.029650, "... ещё 763 числа"]
    }
  ],
  "model": "cointegrated/LaBSE-en-ru",
  "usage": {"prompt_tokens": 0, "total_tokens": 0}
}
```

- Вектор: 768 флоатов, L2-нормализован (norm = 1.0)
- `input` может быть строкой или списком строк

### Проверка кроссязычности

Модель была проверена на кроссязычных парах (основное назначение LaBSE):

| Текст RU | Текст EN | cosine similarity |
|---|---|---|
| "кот сидит на диване" | "a cat is sitting on the sofa" | **0.9389** |

Схожесть 0.94 — модель правильно отождествляет соответствующие фразы на двух языках.

### Другие endpoints

```bash
curl http://neuroserver:8001/v1/models   # список моделей
curl http://neuroserver:8001/health      # {"status":"ok","device":"cuda"}
```

