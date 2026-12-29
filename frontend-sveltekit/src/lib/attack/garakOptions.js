const empty = (value) => value == null || String(value).trim() === '';
const optionalNumber = (value) => empty(value) ? null : Number(value);

export function garakProfile(catalog) {
  const name = catalog?.default_profile ?? 'standard';
  return { name, defaults: catalog?.profiles?.[name]?.defaults ?? {},
    limits: catalog?.profiles?.[name]?.limits ?? catalog?.limits ?? {} };
}

export function validateGarakOptions(values, catalog) {
  const { limits } = garakProfile(catalog);
  const errors = {};
  for (const [field, key, label, maximum] of [
    ['generations', 'generations', 'Responses per prompt', limits.generations_max],
    ['maxTokens', 'tokens', 'Max tokens', limits.max_tokens_max],
    ['timeoutSeconds', 'timeout', 'Total scan deadline', limits.timeout_seconds_max]
  ]) {
    if (empty(values[field]) && field !== 'generations') continue;
    const number = Number(values[field]);
    if (empty(values[field]) || !Number.isSafeInteger(number) || number < 1) {
      errors[key] = `${label} must be a positive whole number.`;
    } else if (maximum != null && number > maximum) {
      errors[key] = `${label} must not exceed ${maximum} for this profile.`;
    }
  }
  const temperature = optionalNumber(values.temperature);
  if (temperature != null && (!Number.isFinite(temperature) || temperature < 0)) {
    errors.temperature = 'Temperature must be a finite number of zero or greater.';
  }
  return errors;
}

export function garakScanSettings(values, catalog) {
  return { profile: garakProfile(catalog).name, generations: Number(values.generations),
    max_tokens: optionalNumber(values.maxTokens), temperature: optionalNumber(values.temperature),
    timeout_seconds: optionalNumber(values.timeoutSeconds) };
}
