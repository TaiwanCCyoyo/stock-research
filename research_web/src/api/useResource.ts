import { useEffect, useState } from "react";

export type Resource<T> =
    | { status: "loading" }
    | { status: "error"; message: string }
    | { status: "loaded"; data: T };

export function useResource<T>(
    requestKey: string,
    load: (signal: AbortSignal) => Promise<T>,
) {
    const [attempt, setAttempt] = useState(0);
    const [stored, setStored] = useState<{
        requestKey: string;
        attempt: number;
        state: Resource<T>;
    } | null>(null);
    useEffect(() => {
        const controller = new AbortController();
        let active = true;
        setStored({ requestKey, attempt, state: { status: "loading" } });
        load(controller.signal)
            .then((data) => {
                if (active && !controller.signal.aborted)
                    setStored({
                        requestKey,
                        attempt,
                        state: { status: "loaded", data },
                    });
            })
            .catch((error: unknown) => {
                if (active && !controller.signal.aborted)
                    setStored({
                        requestKey,
                        attempt,
                        state: {
                            status: "error",
                            message:
                                error instanceof Error
                                    ? error.message
                                    : "資料暫時無法讀取。",
                        },
                    });
            });
        return () => {
            active = false;
            controller.abort();
        };
    }, [requestKey, attempt, load]);
    // A prop/retry change hides the old view immediately, before effect cleanup runs.
    const state: Resource<T> =
        stored?.requestKey === requestKey && stored.attempt === attempt
            ? stored.state
            : { status: "loading" };
    return { state, retry: () => setAttempt((value) => value + 1) };
}
