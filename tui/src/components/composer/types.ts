/** Shared contract for the composer's command callback. */
export type ComposerCommandHandler = (
    id: string,
    args: string,
    rawArgs?: string,
) => void;
