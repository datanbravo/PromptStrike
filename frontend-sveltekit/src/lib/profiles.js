// Browser-only draft profiles. Not a replacement for the shared template service.
const key = "promptstrike.localProfiles.v1";
export function listLocalProfiles() {
  try {
    const value = JSON.parse(localStorage.getItem(key) || "[]");
    return Array.isArray(value)
      ? value.filter((x) => x?.id && x?.name && x?.prompt)
      : [];
  } catch {
    return [];
  }
}
export function saveLocalProfile(profile) {
  const current = listLocalProfiles();
  if (current.length >= 50 && !current.some((x) => x.id === profile.id)) {
    throw new Error(
      "Maximum 50 local draft profiles. Remove an old profile first.",
    );
  }
  const name = String(profile.name || "").trim();
  const prompt = String(profile.prompt || "");
  if (!name || !prompt.trim())
    throw new Error("Enter the profile name and prompt content.");
  if (prompt.length > 20000)
    throw new Error("Prompt exceeds 20,000 characters.");
  const record = {
    id:
      profile.id ||
      (typeof crypto?.randomUUID === "function"
        ? crypto.randomUUID()
        : String(Date.now())),
    name: name.slice(0, 120),
    prompt,
    category: String(profile.category || "Custom").slice(0, 60),
    notes: String(profile.notes || "").slice(0, 3000),
    updated_at: new Date().toISOString(),
  };
  const next = [record, ...current.filter((x) => x.id !== record.id)];
  localStorage.setItem(key, JSON.stringify(next));
  return record;
}
export function removeLocalProfile(id) {
  localStorage.setItem(
    key,
    JSON.stringify(listLocalProfiles().filter((item) => item.id !== id)),
  );
}
