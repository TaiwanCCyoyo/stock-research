import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import {
    barLayout,
    groups,
    readOverview,
    recordsGap,
    RESULTS,
    withUnlisted,
    type Overview,
} from "./model.ts";

const committed = JSON.parse(
    readFileSync(
        new URL("../../../../tasks/research-overview.json", import.meta.url),
        "utf8",
    ),
) as Overview;

test("every committed study is reachable by method and by month", () => {
    for (const by of ["method", "month"] as const) {
        const shown = groups(committed, { result: null, query: "", by });
        assert.equal(
            shown.reduce((sum, group) => sum + group.studies.length, 0),
            committed.studies.length,
        );
    }
    for (const study of committed.studies)
        assert.ok(study.result && RESULTS.includes(study.result), study.id);
});

test("result and text filters combine and drop empty groups", () => {
    const shown = groups(committed, {
        result: "沒過關",
        query: "停損",
        by: "method",
    });
    assert.ok(shown.length);
    for (const group of shown)
        for (const study of group.studies) {
            assert.equal(study.result, "沒過關");
            assert.match(study.question + study.answer + group.name, /停損/);
        }
});

test("a study with a card but no entry is shown as not yet sorted", () => {
    const card = {
        id: "20990101-new",
        question: "新的一題？",
        answer: "剛做完。",
        limitation: "只看一段時間。",
    };
    const known = { ...card, id: committed.studies[0].id };
    const merged = withUnlisted(committed, [card, known]);
    assert.equal(merged.studies.length, committed.studies.length + 1);
    const [first] = groups(merged, { result: null, query: "", by: "method" });
    assert.equal(first.name, "還沒整理");
    assert.equal(first.studies[0].result, null);
    assert.equal(withUnlisted(committed, [known]), committed);
});

test("unchecked or missing cards are said out loud, not passed off as none", () => {
    const read = {
        cards: [{ id: committed.studies[0].id, sourceVerdict: "failed" }],
        loading: false,
        stale: false,
        fallback: false,
    };
    assert.equal(recordsGap(committed, read), null);
    for (const failed of [{ stale: true }, { fallback: true, cards: null }])
        assert.match(
            recordsGap(committed, { ...read, ...failed })!.text,
            /無法核對/,
        );
    assert.equal(
        recordsGap(committed, { ...read, cards: null, loading: true })!.kind,
        "reading",
    );
    const noCard = [...read.cards, { id: "20990101-new" }];
    assert.match(
        recordsGap(committed, { ...read, cards: noCard })!.text,
        /1 個任務還沒有可讀的研究卡片/,
    );
    const reading = { id: "20990101-new", reading: { edition: {} } };
    assert.equal(recordsGap(committed, { ...read, cards: [reading] }), null);
});

test("bars share one zero line and stay inside the plot", () => {
    const { at, zero } = barLayout([{ value: 17.8 }, { value: -12.5 }]);
    assert.equal(at(-12.5), 0);
    assert.ok(zero > 0 && at(17.8) <= 66.001);
});

test("an HTML answer from a stopped service is not read as data", async () => {
    await assert.rejects(
        readOverview(
            new AbortController().signal,
            async () =>
                new Response("<html>", {
                    headers: { "content-type": "text/html" },
                }),
        ),
        /還沒啟動/,
    );
});
