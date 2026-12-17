-- Run only in a disposable test database. All probe objects roll back.
BEGIN;
CREATE TEMP TABLE task (id int PRIMARY KEY, state text, epoch int, deadline timestamptz);
INSERT INTO task VALUES (1,'running',1,clock_timestamp()-interval '1 second');
CREATE TEMP TABLE project (id int PRIMARY KEY, head int);
INSERT INTO project VALUES (1,1);
CREATE TEMP TABLE charge (call_id text PRIMARY KEY, amount int);
CREATE TEMP TABLE budget (remaining int);
INSERT INTO budget VALUES (10);
DO $$
BEGIN
  UPDATE task SET state='succeeded' WHERE id=1 AND state='running'
    AND epoch=1 AND deadline>clock_timestamp();
  IF FOUND THEN RAISE EXCEPTION 'expired lease accepted'; END IF;
  UPDATE task SET epoch=epoch+1, deadline=clock_timestamp()+interval '1 minute'
    WHERE id=1 AND state='running' AND deadline<=clock_timestamp();
  IF NOT FOUND THEN RAISE EXCEPTION 'no recovery'; END IF;
  UPDATE task SET state='succeeded' WHERE id=1 AND state='running'
    AND epoch=1 AND deadline>clock_timestamp();
  IF FOUND THEN RAISE EXCEPTION 'old epoch accepted'; END IF;
  UPDATE task SET state='cancelling' WHERE id=1 AND state='running';
  IF NOT FOUND THEN RAISE EXCEPTION 'cancel lost'; END IF;
  UPDATE task SET state='succeeded' WHERE id=1 AND state='running'
    AND epoch=2 AND deadline>clock_timestamp();
  IF FOUND THEN RAISE EXCEPTION 'cancelled output accepted'; END IF;
  UPDATE project SET head=2 WHERE id=1 AND head=1;
  IF NOT FOUND THEN RAISE EXCEPTION 'first edit lost'; END IF;
  UPDATE project SET head=3 WHERE id=1 AND head=1;
  IF FOUND THEN RAISE EXCEPTION 'stale edit accepted'; END IF;
  FOR i IN 1..2 LOOP
    WITH added AS (
      INSERT INTO charge VALUES ('logical-call',4)
      ON CONFLICT DO NOTHING RETURNING amount
    ) UPDATE budget SET remaining=remaining-added.amount FROM added;
  END LOOP;
  IF (SELECT remaining FROM budget) <> 6 THEN RAISE EXCEPTION 'duplicate hold'; END IF;
END $$;
ROLLBACK;
