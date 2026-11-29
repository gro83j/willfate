CREATE CONSTRAINT person_subject_id IF NOT EXISTS
FOR (n:Person) REQUIRE n.subject_id IS UNIQUE;

CREATE CONSTRAINT test_run_id IF NOT EXISTS
FOR (n:TestRun) REQUIRE n.test_run_id IS UNIQUE;

CREATE CONSTRAINT session_id IF NOT EXISTS
FOR (n:Session) REQUIRE n.session_id IS UNIQUE;

CREATE CONSTRAINT claim_id IF NOT EXISTS
FOR (n:Claim) REQUIRE n.claim_id IS UNIQUE;

CREATE CONSTRAINT feedback_id IF NOT EXISTS
FOR (n:Feedback) REQUIRE n.feedback_id IS UNIQUE;

CREATE CONSTRAINT evidence_id IF NOT EXISTS
FOR (n:Evidence) REQUIRE n.evidence_id IS UNIQUE;

CREATE CONSTRAINT passage_id IF NOT EXISTS
FOR (n:Passage) REQUIRE n.passage_id IS UNIQUE;

CREATE CONSTRAINT book_id IF NOT EXISTS
FOR (n:Book) REQUIRE n.book_id IS UNIQUE;

CREATE INDEX person_test_run IF NOT EXISTS
FOR (n:Person) ON (n.test_run_id);

CREATE INDEX claim_test_run IF NOT EXISTS
FOR (n:Claim) ON (n.test_run_id);

CREATE INDEX feedback_test_run IF NOT EXISTS
FOR (n:Feedback) ON (n.test_run_id);

CREATE INDEX evidence_test_run IF NOT EXISTS
FOR (n:Evidence) ON (n.test_run_id);

CREATE INDEX passage_source_path IF NOT EXISTS
FOR (n:Passage) ON (n.source_path);

