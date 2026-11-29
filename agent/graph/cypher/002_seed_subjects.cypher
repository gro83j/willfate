MERGE (primary:Person {subject_id: "user:primary"})
SET primary.is_test = false,
    primary.display_name = "Primary User",
    primary.updated_at = datetime();

MERGE (run:TestRun {test_run_id: "test-2026-05-04-zhangsan"})
SET run.name = "Zhangsan/Lisi V1 isolation smoke",
    run.source_prefix = "测试",
    run.is_test = true,
    run.updated_at = datetime();

MERGE (zhangsan:Person {subject_id: "test:zhangsan"})
SET zhangsan.display_name = "张三",
    zhangsan.is_test = true,
    zhangsan.test_run_id = "test-2026-05-04-zhangsan",
    zhangsan.source_prefix = "测试",
    zhangsan.updated_at = datetime();

MERGE (lisi:Person {subject_id: "test:lisi"})
SET lisi.display_name = "李四",
    lisi.is_test = true,
    lisi.test_run_id = "test-2026-05-04-zhangsan",
    lisi.source_prefix = "测试",
    lisi.updated_at = datetime();

MERGE (run)-[:HAS_TEST_SUBJECT {is_test: true, test_run_id: "test-2026-05-04-zhangsan"}]->(zhangsan);
MERGE (run)-[:HAS_TEST_SUBJECT {is_test: true, test_run_id: "test-2026-05-04-zhangsan"}]->(lisi);
MERGE (zhangsan)-[:ASKS_ABOUT {is_test: true, test_run_id: "test-2026-05-04-zhangsan"}]->(lisi);

