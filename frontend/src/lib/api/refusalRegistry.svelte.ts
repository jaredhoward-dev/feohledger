/**
 * The coded-refusal registry (`api/codedRefusals.ts`), loaded as a lazy chunk.
 *
 * The registry is ~8 KB gzipped with the status-label tables it reads, and it
 * used to sit in the app shell because `api.ts` imported it statically. It is
 * only ever needed once a response is refused, so the root layout starts this
 * load at startup beside the preloaded `refusal` catalogue slice it states its
 * sentences from (`i18n/catalogues.ts` PRELOADED_SLICES), and nothing waits on
 * it before the first paint.
 *
 * Read it under the same rule as that slice (`api/resolvedOnly.ts`): until the
 * chunk lands, {@link localizeApiDetail} answers `null` — "this build cannot
 * state it yet" — and every caller already renders the server's sentence for
 * `null`. The transport does not depend on that window: `api.ts::
 * localizedApiError` awaits {@link loadRefusalRegistry} before it builds an
 * error's message, as it awaits the slice. `registry` is `$state`, so a
 * template that rendered the fallback re-renders in the reader's language
 * when the chunk lands.
 *
 * A page that BRANCHES on a code imports the constant from
 * `api/refusalCodes.ts`, never the registry, or it would bundle the registry
 * statically again.
 */
import type { MessageKey } from '#lib/i18n/messages.ts';

type Translate = (key: MessageKey, params?: Record<string, string | number>) => string;
type Registry = typeof import('#lib/api/codedRefusals.ts');

let registry = $state.raw<Registry | null>(null);
let loading: Promise<void> | null = null;

/**
 * Load the registry once; later calls share the same promise. A failed chunk
 * fetch (a deploy replaced it, the network dropped) resolves rather than
 * rejects and is retried on the next call, so an error path that awaits this
 * still shows the server's sentence instead of failing a second time.
 */
export function loadRefusalRegistry(): Promise<void> {
	loading ??= import('#lib/api/codedRefusals.ts').then(
		(mod) => {
			registry = mod;
		},
		() => {
			loading = null;
		}
	);
	return loading;
}

/** `codedRefusals.ts::localizeApiDetail`, or `null` while the registry is still loading. */
export function localizeApiDetail(detail: unknown, t: Translate): string | null {
	return registry ? registry.localizeApiDetail(detail, t) : null;
}

/** `codedRefusals.ts::codedRefusalText`, or `null` while the registry is still loading. */
export function codedRefusalText(
	code: string,
	params: Record<string, unknown>,
	t: Translate
): string | null {
	return registry ? registry.codedRefusalText(code, params, t) : null;
}

/**
 * `codedRefusals.ts::openRecordParts`, or none while the registry is still
 * loading: the caller's plainer sentence shows, and re-renders with the kinds
 * once the chunk lands.
 */
export function openRecordParts(holds: unknown, t: Translate): string[] {
	// A successful response reaches this without a refusal having retried the load.
	if (!registry) void loadRefusalRegistry();
	return registry ? registry.openRecordParts(holds, t) : [];
}

/** `codedRefusals.ts::openRecordLinks`, or none while the registry is still loading. */
export function openRecordLinks(
	holds: unknown,
	userId: string,
	t: Translate
): ReturnType<Registry['openRecordLinks']> {
	if (!registry) void loadRefusalRegistry();
	return registry ? registry.openRecordLinks(holds, userId, t) : [];
}
