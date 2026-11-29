// Memory constraints and P0 indexes for Neo4j 5.26 Community.
//
// 执行前重复预检:
// Run these duplicate preflight checks before applying this file. Unique
// constraints can fail when existing dirty data contains duplicate keys.
//
// MATCH (n:BirthProfile) WHERE n.birth_profile_id IS NOT NULL
// WITH n.birth_profile_id AS key, count(*) AS count
// WHERE count > 1
// RETURN key, count
// ORDER BY count DESC LIMIT 25
//
// MATCH (n:BirthProfile) WHERE n.active_key IS NOT NULL
// WITH n.active_key AS key, count(*) AS count
// WHERE count > 1
// RETURN key, count
// ORDER BY count DESC LIMIT 25
//
// MATCH (n:MemorySummary) WHERE n.summary_id IS NOT NULL
// WITH n.summary_id AS key, count(*) AS count
// WHERE count > 1
// RETURN key, count
// ORDER BY count DESC LIMIT 25
//
// MATCH (n:Session) WHERE n.session_id IS NOT NULL
// WITH n.session_id AS key, count(*) AS count
// WHERE count > 1
// RETURN key, count
// ORDER BY count DESC LIMIT 25

CREATE CONSTRAINT person_subject_id IF NOT EXISTS
FOR (n:Person) REQUIRE n.subject_id IS UNIQUE;

CREATE CONSTRAINT test_run_id IF NOT EXISTS
FOR (n:TestRun) REQUIRE n.test_run_id IS UNIQUE;

CREATE CONSTRAINT agent_mode_name IF NOT EXISTS
FOR (n:AgentMode) REQUIRE n.name IS UNIQUE;

CREATE CONSTRAINT session_id IF NOT EXISTS
FOR (n:Session) REQUIRE n.session_id IS UNIQUE;

CREATE CONSTRAINT claim_id IF NOT EXISTS
FOR (n:Claim) REQUIRE n.claim_id IS UNIQUE;

CREATE CONSTRAINT feedback_id IF NOT EXISTS
FOR (n:Feedback) REQUIRE n.feedback_id IS UNIQUE;

CREATE CONSTRAINT birth_profile_id IF NOT EXISTS
FOR (n:BirthProfile) REQUIRE n.birth_profile_id IS UNIQUE;

CREATE CONSTRAINT birth_profile_active_key IF NOT EXISTS
FOR (n:BirthProfile) REQUIRE n.active_key IS UNIQUE;

CREATE CONSTRAINT memory_summary_id IF NOT EXISTS
FOR (n:MemorySummary) REQUIRE n.summary_id IS UNIQUE;

CREATE CONSTRAINT memory_topic_id IF NOT EXISTS
FOR (n:MemoryTopic) REQUIRE n.topic_id IS UNIQUE;

CREATE CONSTRAINT session_bucket_id IF NOT EXISTS
FOR (n:SessionBucket) REQUIRE n.bucket_id IS UNIQUE;

CREATE CONSTRAINT profile_perspective_id IF NOT EXISTS
FOR (n:ProfilePerspective) REQUIRE n.perspective_id IS UNIQUE;

CREATE CONSTRAINT emotional_state_id IF NOT EXISTS
FOR (n:EmotionalState) REQUIRE n.state_id IS UNIQUE;

CREATE CONSTRAINT response_style_id IF NOT EXISTS
FOR (n:ResponseStyle) REQUIRE n.style_id IS UNIQUE;

CREATE CONSTRAINT mode_order_preference_id IF NOT EXISTS
FOR (n:ModeOrderPreference) REQUIRE n.preference_id IS UNIQUE;

CREATE CONSTRAINT mbti_profile_id IF NOT EXISTS
FOR (n:MBTIProfile) REQUIRE n.mbti_profile_id IS UNIQUE;

CREATE CONSTRAINT personality_evaluation_id IF NOT EXISTS
FOR (n:PersonalityEvaluation) REQUIRE n.evaluation_id IS UNIQUE;

CREATE CONSTRAINT life_event_id IF NOT EXISTS
FOR (n:LifeEvent) REQUIRE n.event_id IS UNIQUE;

CREATE CONSTRAINT support_need_id IF NOT EXISTS
FOR (n:SupportNeed) REQUIRE n.need_id IS UNIQUE;

CREATE CONSTRAINT psych_theme_id IF NOT EXISTS
FOR (n:PsychTheme) REQUIRE n.theme_id IS UNIQUE;

CREATE CONSTRAINT goal_id IF NOT EXISTS
FOR (n:Goal) REQUIRE n.goal_id IS UNIQUE;

CREATE CONSTRAINT problem_id IF NOT EXISTS
FOR (n:Problem) REQUIRE n.problem_id IS UNIQUE;

CREATE CONSTRAINT learning_goal_id IF NOT EXISTS
FOR (n:LearningGoal) REQUIRE n.learning_goal_id IS UNIQUE;

CREATE CONSTRAINT reading_preference_id IF NOT EXISTS
FOR (n:ReadingPreference) REQUIRE n.reading_preference_id IS UNIQUE;

CREATE CONSTRAINT evidence_id IF NOT EXISTS
FOR (n:Evidence) REQUIRE n.evidence_id IS UNIQUE;

CREATE CONSTRAINT passage_id IF NOT EXISTS
FOR (n:Passage) REQUIRE n.passage_id IS UNIQUE;

CREATE CONSTRAINT book_id IF NOT EXISTS
FOR (n:Book) REQUIRE n.book_id IS UNIQUE;

CREATE INDEX claim_subject_created_at IF NOT EXISTS
FOR (n:Claim) ON (n.subject_id, n.created_at);

CREATE INDEX session_subject_created_at IF NOT EXISTS
FOR (n:Session) ON (n.subject_id, n.created_at);

CREATE INDEX feedback_subject_created_at IF NOT EXISTS
FOR (n:Feedback) ON (n.subject_id, n.created_at);

CREATE INDEX birth_profile_subject_status IF NOT EXISTS
FOR (n:BirthProfile) ON (n.subject_id, n.status);

CREATE INDEX emotional_state_subject_created_at IF NOT EXISTS
FOR (n:EmotionalState) ON (n.subject_id, n.created_at);

CREATE INDEX memory_summary_subject_created_at IF NOT EXISTS
FOR (n:MemorySummary) ON (n.subject_id, n.created_at);

CREATE INDEX memory_topic_subject_key IF NOT EXISTS
FOR (n:MemoryTopic) ON (n.subject_id, n.topic_key);

CREATE INDEX session_bucket_subject_month IF NOT EXISTS
FOR (n:SessionBucket) ON (n.subject_id, n.bucket_month);

CREATE INDEX profile_perspective_subject_kind IF NOT EXISTS
FOR (n:ProfilePerspective) ON (n.subject_id, n.profile_kind);

CREATE VECTOR INDEX claim_memory_embedding_local_v1 IF NOT EXISTS
FOR (n:Claim) ON (n.memory_embedding_local_v1)
OPTIONS {indexConfig: {`vector.dimensions`: 256, `vector.similarity_function`: 'cosine'}};

CREATE VECTOR INDEX memory_topic_embedding_local_v1 IF NOT EXISTS
FOR (n:MemoryTopic) ON (n.memory_embedding_local_v1)
OPTIONS {indexConfig: {`vector.dimensions`: 256, `vector.similarity_function`: 'cosine'}};
