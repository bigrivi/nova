import type { NovaCheckpoint } from "../types/nova";

/**
 * Normalise a checkpoint summary's `files` field. The backend currently
 * returns a count; an array of paths is accepted too.
 */
export function checkpointFileCount(
    checkpoint: Pick<NovaCheckpoint, "files">,
): number {
    return Array.isArray(checkpoint.files)
        ? checkpoint.files.length
        : checkpoint.files;
}

/**
 * Paths of a checkpoint's captured files; empty when the backend only
 * returned a count.
 */
export function checkpointFilePaths(
    checkpoint: Pick<NovaCheckpoint, "files">,
): string[] {
    return Array.isArray(checkpoint.files) ? checkpoint.files : [];
}

/** Number of files the checkpoint could not capture when it was recorded. */
export function checkpointSkippedCount(
    checkpoint: Pick<NovaCheckpoint, "skipped">,
): number {
    return Array.isArray(checkpoint.skipped)
        ? checkpoint.skipped.length
        : checkpoint.skipped;
}
