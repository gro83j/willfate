MATCH ()-[r {test_run_id: "test-2026-05-04-zhangsan"}]-()
DELETE r;

MATCH (n {test_run_id: "test-2026-05-04-zhangsan"})
DETACH DELETE n;

