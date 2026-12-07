/**
 * Per-field confidence from an extraction's stored raw answer
 * (`GET /api/invoices/{id}/extraction` → `raw_result`), for the confidence
 * dots beside the invoice modal's fields.
 *
 * The raw answer comes in two shapes, and both are stored:
 *
 * - **Claude** (`claude_vision`, since decisions §696): each field a plain
 *   value at its own level, its confidence under the same name in a sibling
 *   `confidence` object — `{"amount": "1200.00", "confidence": {"amount": 0.96}}`.
 *   The API cannot compile a schema with a `{value, confidence}` object per
 *   field, so Claude no longer answers in that shape.
 * - **Per-field objects** (the free-text adapters, the mock, and every Claude
 *   read stored before §696): `{"amount": {"value": "1200.00", "confidence": 0.96}}`.
 *
 * A field with no value (null, or a blank string) gets no entry: many adapters
 * report a 0% confidence on a blank field, which would put a misleading dot
 * beside an empty input.
 */
export type FieldConfidence = Record<string, number>;

function hasValue(v: unknown): boolean {
	return v !== null && v !== undefined && !(typeof v === 'string' && v.trim() === '');
}

export function fieldConfidences(raw: Record<string, unknown> | null | undefined): FieldConfidence {
	const conf: FieldConfidence = {};
	if (!raw || typeof raw !== 'object') return conf;
	const sibling = raw.confidence;
	const siblingMap =
		sibling && typeof sibling === 'object' && !Array.isArray(sibling)
			? (sibling as Record<string, unknown>)
			: null;

	for (const [key, val] of Object.entries(raw)) {
		if (key === 'confidence' && siblingMap) continue;
		if (val && typeof val === 'object' && !Array.isArray(val)) {
			if (!('confidence' in val) || !('value' in val)) continue;
			const field = val as { value: unknown; confidence: unknown };
			if (!hasValue(field.value) || typeof field.confidence !== 'number') continue;
			conf[key] = field.confidence;
			continue;
		}
		if (!siblingMap || !hasValue(val)) continue;
		const score = siblingMap[key];
		if (typeof score === 'number') conf[key] = score;
	}
	return conf;
}
