import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from "react";
import { ar } from "./ar";
import {
  en,
  type TranslationCatalog,
  type TranslationKey,
  type TranslationVars,
} from "./en";

export type { TranslationCatalog, TranslationKey, TranslationVars } from "./en";
export { ar, en };

export type Locale = "en" | "ar";
export type Direction = "ltr" | "rtl";

export type I18nErrorCode =
  | "invalid_locale"
  | "missing_provider"
  | "missing_key"
  | "missing_interpolation";

export class I18nError extends Error {
  readonly code: I18nErrorCode;

  constructor(code: I18nErrorCode, message: string) {
    super(message);
    this.name = "I18nError";
    this.code = code;
  }
}

export const LOCALES: readonly Locale[] = ["en", "ar"] as const;
export const DEFAULT_LOCALE: Locale = "en";
export const LOCALE_STORAGE_KEY = "dispatchiq-locale";

const CATALOGS: Record<Locale, TranslationCatalog> = { en, ar };
const DIRECTIONS: Record<Locale, Direction> = { en: "ltr", ar: "rtl" };

function assertLocale(value: unknown): asserts value is Locale {
  if (value !== "en" && value !== "ar") {
    throw new I18nError("invalid_locale", `Unsupported locale: ${String(value)}`);
  }
}

function readStoredLocale(): Locale {
  if (typeof window === "undefined") return DEFAULT_LOCALE;
  try {
    const stored = window.localStorage.getItem(LOCALE_STORAGE_KEY);
    if (stored === "en" || stored === "ar") return stored;
  } catch {
    // Storage can be unavailable in private browsing or restricted frames.
  }
  return DEFAULT_LOCALE;
}

function persistLocale(locale: Locale): void {
  if (typeof window === "undefined") return;
  try {
    window.localStorage.setItem(LOCALE_STORAGE_KEY, locale);
  } catch {
    // In-memory locale switching still works when storage is unavailable.
  }
}

export function directionForLocale(locale: Locale): Direction {
  assertLocale(locale);
  return DIRECTIONS[locale];
}

export function translate(
  locale: Locale,
  key: TranslationKey,
  vars?: TranslationVars
): string {
  assertLocale(locale);
  const catalog = CATALOGS[locale];
  if (!Object.prototype.hasOwnProperty.call(catalog, key)) {
    throw new I18nError(
      "missing_key",
      `Missing translation key "${String(key)}" for locale "${locale}".`
    );
  }
  const template = catalog[key];
  if (typeof template !== "string" || template.length === 0) {
    throw new I18nError(
      "missing_key",
      `Translation key "${String(key)}" for locale "${locale}" is empty or invalid.`
    );
  }
  return template.replace(/\{([a-zA-Z0-9_]+)\}/g, (_match, name: string) => {
    const value = vars?.[name];
    if (value === undefined || value === null) {
      throw new I18nError(
        "missing_interpolation",
        `Missing interpolation variable "${name}" for key "${String(key)}".`
      );
    }
    return String(value);
  });
}

export interface I18nContextValue {
  locale: Locale;
  dir: Direction;
  setLocale: (locale: Locale) => void;
  toggleLocale: () => void;
  t: (key: TranslationKey, vars?: TranslationVars) => string;
}

const I18nContext = createContext<I18nContextValue | null>(null);

export interface I18nProviderProps {
  children: ReactNode;
  initialLocale?: Locale;
}

export function I18nProvider({ children, initialLocale }: I18nProviderProps) {
  if (initialLocale !== undefined) assertLocale(initialLocale);

  const [locale, setLocaleState] = useState<Locale>(() =>
    initialLocale !== undefined ? initialLocale : readStoredLocale()
  );
  const dir = DIRECTIONS[locale];

  const setLocale = useCallback((nextLocale: Locale) => {
    assertLocale(nextLocale);
    setLocaleState(nextLocale);
    persistLocale(nextLocale);
  }, []);

  const toggleLocale = useCallback(() => {
    const nextLocale: Locale = locale === "en" ? "ar" : "en";
    setLocale(nextLocale);
  }, [locale, setLocale]);

  const t = useCallback(
    (key: TranslationKey, vars?: TranslationVars) => translate(locale, key, vars),
    [locale]
  );

  const initialDocumentRef = useRef<{ lang: string; dir: string } | null>(null);

  useEffect(() => {
    if (typeof document === "undefined") return;
    const root = document.documentElement;
    if (initialDocumentRef.current === null) {
      initialDocumentRef.current = { lang: root.lang, dir: root.dir };
    }
    root.lang = locale;
    root.dir = dir;
  }, [locale, dir]);

  useEffect(() => {
    return () => {
      if (typeof document === "undefined") return;
      const initial = initialDocumentRef.current;
      if (initial) {
        document.documentElement.lang = initial.lang;
        document.documentElement.dir = initial.dir;
      }
    };
  }, []);

  const value = useMemo<I18nContextValue>(
    () => ({ locale, dir, setLocale, toggleLocale, t }),
    [locale, dir, setLocale, toggleLocale, t]
  );

  return <I18nContext.Provider value={value}>{children}</I18nContext.Provider>;
}

export function useI18n(): I18nContextValue {
  const context = useContext(I18nContext);
  if (!context) {
    throw new I18nError(
      "missing_provider",
      "useI18n must be used within an I18nProvider."
    );
  }
  return context;
}

export function useOptionalI18n(): I18nContextValue | null {
  return useContext(I18nContext);
}
