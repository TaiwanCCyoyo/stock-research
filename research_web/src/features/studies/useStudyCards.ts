import { withReportEntry } from "./reading";
import { useEffect, useMemo, useState } from "react";
import { useStudioHistory, useStudioIndex } from "../../api/strategyStudio";
import { useReportIndex } from "../report-library/useReportIndex";
import { money } from "../strategies/format";
import { strategyTitle } from "../strategies/presentation";
import {
    cardFromHistory,
    cardFromReport,
    cardFromRun,
    mergeStudyCards,
    type StudyCard,
} from "./model";
import {
    markStale,
    studiesFailed,
    studiesLoaded,
    type StudiesState,
} from "./studiesState";
import {
    cardsFromStudies,
    hiddenCount,
    readStudies,
    type StudiesResponse,
} from "./v2";

// The last good response, kept for this browser session so moving between
// home and the research page shows cards at once while a refresh runs.
let lastStudies: StudiesResponse | null = null;

function useStudiesV2() {
    const [state, setState] = useState<StudiesState>(() => ({
        data: lastStudies,
        error: "",
        stale: false,
    }));
    const [retry, setRetry] = useState(0);
    useEffect(() => {
        const control = new AbortController();
        const timer = setTimeout(() => {
            control.abort();
            setState((current) =>
                studiesFailed(current, "研究資料讀取逾時，請重試。"),
            );
        }, 20000);
        readStudies(control.signal)
            .then((data) => {
                if (control.signal.aborted) return;
                lastStudies = data;
                setState(studiesLoaded(data));
            })
            .catch((cause: Error) => {
                if (cause.name === "AbortError") return;
                setState((current) =>
                    studiesFailed(
                        current,
                        cause.message || "研究卡片暫時讀不到。",
                    ),
                );
            })
            .finally(() => clearTimeout(timer));
        return () => {
            clearTimeout(timer);
            control.abort();
        };
    }, [retry]);
    return { ...state, retry: () => setRetry((n) => n + 1) };
}

/** Research cards from GET /studies (study-card.v2). When that service is
 *  unavailable, falls back to the saved history, the static web-report index
 *  and the archived account runs so the page never loses its report links. */
export function useStudyCards() {
    const studies = useStudiesV2();
    // Fall back only when there is nothing to show; a failed refresh of
    // shown cards marks them stale instead.
    const fallback = !studies.data && !!studies.error;
    const history = useStudioHistory(),
        index = useStudioIndex(),
        reportIndex = useReportIndex();
    const cards = useMemo<StudyCard[] | null>(() => {
        // A successful /studies response is authoritative: a card it omits
        // failed source checks and must not return through the report index.
        if (studies.data) {
            const shown = cardsFromStudies(studies.data);
            return studies.stale ? markStale(shown) : shown;
        }
        if (!fallback) return null;
        const runs = (index.data?.runs ?? []).map((run) =>
            cardFromRun(
                run,
                strategyTitle(run),
                `${money(run.initialCapital)} 變成 ${money(run.finalEquity)}。`,
            ),
        );
        const merged = mergeStudyCards(
            history.data?.items.map(cardFromHistory) ?? null,
            reportIndex.reports?.map(cardFromReport) ?? null,
        );
        return merged && [...merged, ...runs].map(withReportEntry);
    }, [
        studies.data,
        studies.stale,
        fallback,
        history.data,
        index.data,
        reportIndex.reports,
    ]);
    return {
        cards,
        hidden: studies.data ? hiddenCount(studies.data) : 0,
        partial: fallback && !history.data && !!history.error && !!cards,
        stale: studies.stale,
        fallback,
        synthetic: history.data?.source?.mode === "public-synthetic",
        source: fallback ? history.data?.source : undefined,
        loading: !studies.data && (!fallback || history.loading),
        error: fallback && !cards ? history.error || studies.error : "",
        retry: () => {
            studies.retry();
            history.retry();
            index.retry();
        },
    };
}
