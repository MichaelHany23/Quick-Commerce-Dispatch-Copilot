/**
 * Deterministic per-action idempotency key tracker.
 *
 * The same action signature (for example order + plan version + target
 * priority) keeps the same key across retries so a transient network failure
 * cannot create a duplicate state change. A successful confirmation advances
 * the generation so a later, separate action with the same target gets a new
 * key instead of hitting an idempotency conflict on the server.
 */
export class IdempotencyKeyTracker {
  private readonly generations = new Map<string, number>();

  nextKey(scope: string, readablePart: string, signature: string): string {
    const generation = this.generations.get(this.counterKey(scope, signature)) ?? 0;
    const safeReadable = sanitizePart(readablePart);
    return `${scope}:${safeReadable}:${hashSignature(signature)}:${generation}`;
  }

  confirmSuccess(scope: string, signature: string): void {
    const key = this.counterKey(scope, signature);
    const generation = this.generations.get(key) ?? 0;
    this.generations.set(key, generation + 1);
  }

  private counterKey(scope: string, signature: string): string {
    return `${scope}|${signature}`;
  }
}

function sanitizePart(value: string): string {
  const cleaned = value.replace(/[^a-zA-Z0-9._-]/g, "-");
  return cleaned.length > 0 ? cleaned : "action";
}

function hashSignature(value: string): string {
  let hash = 2166136261;
  for (let index = 0; index < value.length; index += 1) {
    hash ^= value.charCodeAt(index);
    hash = Math.imul(hash, 16777619);
  }
  return (hash >>> 0).toString(16).padStart(8, "0");
}
