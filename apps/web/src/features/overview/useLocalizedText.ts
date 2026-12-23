import { useCallback } from "react";
import {
  translate,
  useOptionalI18n,
  type TranslationKey,
  type TranslationVars,
} from "../../i18n";

export type LocalizedText = (key: TranslationKey, vars?: TranslationVars) => string;

/**
 * Translate U02 copy through the U01 i18n provider and degrade explicitly to
 * the English catalog when a feature is rendered standalone (for example in
 * legacy unit tests or embedded panels without a provider).
 */
export function useLocalizedText(): LocalizedText {
  const i18n = useOptionalI18n();
  return useCallback<LocalizedText>(
    (key, vars) => (i18n ? i18n.t(key, vars) : translate("en", key, vars)),
    [i18n]
  );
}
