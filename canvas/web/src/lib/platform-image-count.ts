// Saved canvas nodes and plugins may carry a count from a different model.
export function isSingleImageModel(name?: string | null): boolean {
    return /^(?:platform::)?codex-(?:image|edit)-v1$/.test(name ?? "");
}

export function platformImageCount(name: string | null | undefined, requested: string | number): string {
    return isSingleImageModel(name) ? "1" : String(requested);
}
