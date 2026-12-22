import { useCallback, useEffect, useRef, useState } from "react";

export function errorMessage(error: unknown): string {
  return error instanceof Error ? error.message : "Something went wrong.";
}

export interface Resource<T> {
  data: T | undefined;
  error: string | undefined;
  reload: () => Promise<void>;
  set: (value: T) => void;
}

/** Load data for a view. A slow answer to an old request never replaces a newer one. */
export function useResource<T>(load: () => Promise<T>, key: string): Resource<T> {
  const [state, setState] = useState<{ key: string; data?: T; error?: string }>({ key });
  const loader = useRef(load);
  loader.current = load;
  const latest = useRef(0);

  const reload = useCallback(async () => {
    const id = ++latest.current;
    try {
      const data = await loader.current();
      if (id === latest.current) setState({ key, data });
    } catch (error) {
      if (id === latest.current) setState((s) => ({ key, data: s.key === key ? s.data : undefined, error: errorMessage(error) }));
    }
  }, [key]);

  useEffect(() => {
    void reload();
    return () => {
      latest.current++;
    };
  }, [reload]);

  const set = useCallback((data: T) => {
    latest.current++;
    setState({ key, data });
  }, [key]);

  const current = state.key === key;
  return { data: current ? state.data : undefined, error: current ? state.error : undefined, reload, set };
}

/** Run one action at a time and keep its error for display. */
export function useAction() {
  const [busy, setBusy] = useState<string>();
  const [error, setError] = useState<string>();
  const run = useCallback(async (name: string, action: () => Promise<unknown>) => {
    setBusy(name);
    setError(undefined);
    try {
      await action();
      return true;
    } catch (e) {
      setError(errorMessage(e));
      return false;
    } finally {
      setBusy(undefined);
    }
  }, []);
  return { busy, error, run };
}

export function useHash(): string {
  const read = () => window.location.hash.replace(/^#/, "") || "/";
  const [hash, setHash] = useState(read);
  useEffect(() => {
    const update = () => setHash(read());
    window.addEventListener("hashchange", update);
    return () => window.removeEventListener("hashchange", update);
  }, []);
  return hash;
}
