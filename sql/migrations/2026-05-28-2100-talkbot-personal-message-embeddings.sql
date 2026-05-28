DO $$
DECLARE
    v_constraint_name TEXT;
BEGIN
    SELECT conname
      INTO v_constraint_name
     FROM pg_constraint
     WHERE conrelid = 'message_embeddings'::regclass
       AND contype = 'f'
       AND confrelid = 'messages'::regclass
     LIMIT 1;

    IF v_constraint_name IS NOT NULL THEN
        EXECUTE 'ALTER TABLE message_embeddings DROP CONSTRAINT ' || quote_ident(v_constraint_name);
    END IF;
END
$$;

-- Убираем строгую FK на messages, чтобы хранить эмбеддинги и для личных сообщений.
