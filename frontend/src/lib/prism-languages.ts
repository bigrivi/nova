import { useEffect, useMemo, useState } from "react";
import Prism, { type PrismGrammar } from "prismjs";

const PRISM_LANGUAGE_ALIASES: Record<string, string> = {
    csharp: "csharp",
    docker: "docker",
    dockerfile: "docker",
    js: "javascript",
    jsx: "jsx",
    md: "markdown",
    py: "python",
    rb: "ruby",
    rs: "rust",
    sh: "bash",
    shell: "bash",
    ts: "typescript",
    tsx: "tsx",
    yml: "yaml",
    zsh: "bash",
};

const LANGUAGE_LOADERS: Record<string, () => Promise<unknown>> = {
    bash: () => import("prismjs/components/prism-bash"),
    csharp: () => import("prismjs/components/prism-csharp"),
    diff: () => import("prismjs/components/prism-diff"),
    docker: () => import("prismjs/components/prism-docker"),
    go: () => import("prismjs/components/prism-go"),
    java: () => import("prismjs/components/prism-java"),
    json: () => import("prismjs/components/prism-json"),
    jsx: () => import("prismjs/components/prism-jsx"),
    markdown: () => import("prismjs/components/prism-markdown"),
    python: () => import("prismjs/components/prism-python"),
    ruby: () => import("prismjs/components/prism-ruby"),
    rust: () => import("prismjs/components/prism-rust"),
    sql: () => import("prismjs/components/prism-sql"),
    tsx: async () => {
        await Promise.all([
            loadPrismLanguage("typescript"),
            loadPrismLanguage("jsx"),
        ]);
        await import("prismjs/components/prism-tsx");
    },
    typescript: () => import("prismjs/components/prism-typescript"),
    yaml: () => import("prismjs/components/prism-yaml"),
};

const pendingLoads = new Map<string, Promise<boolean>>();

/**
 * Normalize a markdown code-fence language into a Prism grammar name,
 * applying the shared alias map.
 *
 * Args:
 *     language: Raw fence info string or language class.
 *
 * Returns:
 *     The Prism language name, or null when the input names no language.
 */
export function normalizePrismLanguage(
    language: string | undefined,
): string | null {
    if (!language) {
        return null;
    }

    const normalized = language
        .replace(/^language-/, "")
        .trim()
        .toLowerCase()
        .split(/[\s{]/)[0];

    if (!normalized) {
        return null;
    }

    return PRISM_LANGUAGE_ALIASES[normalized] ?? normalized;
}

function hasGrammar(language: string): boolean {
    return Prism.languages[language] !== undefined;
}

async function runLoader(language: string): Promise<boolean> {
    const loader = LANGUAGE_LOADERS[language];
    if (!loader) {
        return false;
    }
    try {
        await loader();
    } catch (error) {
        console.error("Failed to load Prism language:", language, error);
        return false;
    }
    return hasGrammar(language);
}

/**
 * Load the Prism grammar for a language on demand. Resolves true once the
 * grammar is available; unknown languages and failed loads resolve false so
 * callers can keep rendering unhighlighted code.
 *
 * Args:
 *     language: Raw or already-normalized language name.
 *
 * Returns:
 *     Whether the grammar is available after the load attempt.
 */
export async function loadPrismLanguage(language: string): Promise<boolean> {
    const normalized = normalizePrismLanguage(language);
    if (!normalized) {
        return false;
    }
    if (hasGrammar(normalized)) {
        return true;
    }
    const existing = pendingLoads.get(normalized);
    if (existing) {
        return existing;
    }
    const load = runLoader(normalized).finally(() => {
        pendingLoads.delete(normalized);
    });
    pendingLoads.set(normalized, load);
    return load;
}

export interface PrismLanguageState {
    /** Normalized language name, or null while unavailable/unknown. */
    language: string | null;
    /** Loaded grammar, or null while unavailable/unknown. */
    grammar: PrismGrammar | null;
}

/**
 * Resolve and lazily load the Prism grammar for a code block's language,
 * re-rendering the caller once the dynamic grammar import settles.
 *
 * Args:
 *     language: Raw language name from a code fence or tool call.
 *
 * Returns:
 *     The resolved language and loaded grammar, both null until available.
 */
export function usePrismLanguage(
    language: string | undefined,
): PrismLanguageState {
    const normalized = useMemo(
        () => normalizePrismLanguage(language),
        [language],
    );
    const [loaded, setLoaded] = useState<string | null>(() =>
        normalized && hasGrammar(normalized) ? normalized : null,
    );

    useEffect(() => {
        if (!normalized || hasGrammar(normalized)) {
            return;
        }
        let cancelled = false;
        void loadPrismLanguage(normalized).then((available) => {
            if (!cancelled && available) {
                setLoaded(normalized);
            }
        });
        return () => {
            cancelled = true;
        };
    }, [normalized]);

    const ready =
        normalized !== null &&
        (hasGrammar(normalized) || loaded === normalized);
    const grammar = ready ? (Prism.languages[normalized] ?? null) : null;
    return {
        language: grammar ? normalized : null,
        grammar,
    };
}
