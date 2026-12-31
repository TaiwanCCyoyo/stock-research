import { useEffect, useRef, useState } from "react";
import { apiUrl } from "../../api/base";
import { loadPreviews, openMainDashboard, type PreviewIndex } from "./model";
import "./previews.css";

/** Shown only inside a registered development preview, never on the main Dashboard. */
export function PreviewReturn() {
    const [current, setCurrent] = useState<PreviewIndex["current"]>(null);
    const [pending, setPending] = useState(false);
    const [error, setError] = useState("");
    const launch = useRef<AbortController | null>(null);

    useEffect(() => {
        const controller = new AbortController();
        loadPreviews(apiUrl("development-previews"), controller.signal).then(
            (index) => {
                if (!controller.signal.aborted) setCurrent(index.current);
            },
            () => {
                /* Without the local preview service this is the main Dashboard. */
            },
        );
        return () => {
            controller.abort();
            const active = launch.current;
            launch.current = null;
            active?.abort();
        };
    }, []);

    if (!current) return null;

    const returnToMain = async () => {
        if (launch.current) return;
        const controller = new AbortController();
        launch.current = controller;
        setPending(true);
        setError("");
        try {
            const url = await openMainDashboard(
                apiUrl("development-main"),
                current.mainUrl,
                controller.signal,
            );
            if (!controller.signal.aborted) window.location.assign(url);
        } catch (reason) {
            if (!controller.signal.aborted)
                setError(
                    reason instanceof Error
                        ? reason.message
                        : "正式版暫時無法開啟，請稍後重試。",
                );
        } finally {
            if (launch.current === controller) {
                launch.current = null;
                setPending(false);
            }
        }
    };

    const cancel = () => {
        launch.current?.abort();
        launch.current = null;
        setPending(false);
        setError("");
    };

    return (
        <div className="dp-control">
            <span className="dp-context">
                <span title={current.title}>
                    開發預覽{current.pr ? ` · PR #${current.pr}` : ""}
                </span>
                <button
                    className="dp-return"
                    disabled={pending}
                    onClick={() => void returnToMain()}
                >
                    {pending ? "正在開啟正式版…" : "返回正式版"}
                </button>
            </span>
            {(pending || error) && (
                <section
                    className="dp-main-feedback"
                    aria-label="返回正式版狀態"
                >
                    <p role="status" aria-live="polite">
                        {pending ? "正在開啟正式版…" : error}
                    </p>
                    {pending ? (
                        <button onClick={cancel}>取消等待</button>
                    ) : (
                        <div>
                            <button onClick={() => void returnToMain()}>
                                重試
                            </button>
                            <button onClick={() => setError("")}>關閉</button>
                        </div>
                    )}
                </section>
            )}
        </div>
    );
}
