MERGE (run:TestRun {test_run_id: "test-2026-05-04-zhangsan"})
SET run.is_test = true,
    run.source_prefix = "测试",
    run.started_at = coalesce(run.started_at, datetime()),
    run.updated_at = datetime();

MATCH (run:TestRun {test_run_id: "test-2026-05-04-zhangsan"})
MERGE (zhangsan:Person {subject_id: "test:zhangsan"})
SET zhangsan.display_name = "张三",
    zhangsan.is_test = true,
    zhangsan.test_run_id = run.test_run_id,
    zhangsan.source_prefix = "测试",
    zhangsan.updated_at = datetime();

MATCH (run:TestRun {test_run_id: "test-2026-05-04-zhangsan"})
MERGE (lisi:Person {subject_id: "test:lisi"})
SET lisi.display_name = "李四",
    lisi.is_test = true,
    lisi.test_run_id = run.test_run_id,
    lisi.source_prefix = "测试",
    lisi.updated_at = datetime();

MATCH (run:TestRun {test_run_id: "test-2026-05-04-zhangsan"})
MATCH (zhangsan:Person {subject_id: "test:zhangsan"})
MERGE (run)-[:HAS_TEST_SUBJECT {is_test: true, test_run_id: "test-2026-05-04-zhangsan"}]->(zhangsan);

MATCH (run:TestRun {test_run_id: "test-2026-05-04-zhangsan"})
MATCH (lisi:Person {subject_id: "test:lisi"})
MERGE (run)-[:HAS_TEST_SUBJECT {is_test: true, test_run_id: "test-2026-05-04-zhangsan"}]->(lisi);
