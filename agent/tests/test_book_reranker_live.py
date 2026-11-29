"""Opt-in, local CPU-only canary. No LLM and no download during tests."""
import os
import pytest

from fortune_agents.book_reranker import semantic_scores


@pytest.mark.skipif(os.getenv('WILLFATE_RERANK_INTEGRATION') != '1', reason='explicit local-model integration only')
def test_bge_prefers_applicable_passages_over_topic_words_and_wrong_palaces():
    cases = [
        ('八字事业晋升条件', '官印相生须察日主强弱、印绶护身，方论仕途与职位。', '事业事业事业。目录前言与参考文献索引。'),
        ('紫微婚姻中的配偶关系', '夫妻宫看婚姻，须参三方四正及流年，不可只凭桃花断定配偶。', '子女宫见桃花星红鸾天喜咸池，主子女数量与女儿。'),
        ('奇门找工作的方向', '求职察开门、值符所在宫位及日干，结合生克旺衰判断机会。', '奇门财运求财看生门，房屋风水还须看方位。'),
        ('财多身弱怎么解释', '财多身弱须得印比扶身，财星多不等于可任财。', '五行生克有金木水火土，金生水水生木。'),
        ('升学考试有什么条件', '科甲须察文昌、印绶与岁运配合，不可把学业成绩归于单一神煞。', '婚姻嫁娶看夫妻宫，父母宫不直接说明学业考试。'),
        ('五行的生克关系', '木生火，火生土，土生金，金生水，水生木；生克须结合时令。', '作者序言说明本书的版本源流，读者可按目录查找五行生克。'),
    ]
    successes = 0
    timings = []
    for question, relevant, hard_negative in cases:
        scores, status = semantic_scores(question, [relevant, hard_negative])
        assert status['status'] == 'used', status
        successes += scores[0] > scores[1]
        timings.append(status['duration_ms'])
    print({'correct_pairs':successes,'total_pairs':len(cases),'duration_ms':timings})
    assert successes == len(cases)
