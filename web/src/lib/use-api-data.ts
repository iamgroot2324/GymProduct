"use client";

import { describeError } from "@gymnexus/api-client";
import { useCallback, useEffect, useEffectEvent, useState } from "react";

interface Result<T> {
  key: string;
  nonce: number;
  data?: T;
  error?: string;
}

/**
 * Load data for a resource identified by `key` (null = don't load yet).
 * Keeps showing the previous data for the same key while reloading.
 */
export function useApiData<T>(key: string | null, load: () => Promise<T>) {
  const [nonce, setNonce] = useState(0);
  const [result, setResult] = useState<Result<T> | null>(null);
  const runLoad = useEffectEvent(() => load());

  useEffect(() => {
    if (key === null) return;
    let active = true;
    runLoad().then(
      (data) => {
        if (active) setResult({ key, nonce, data });
      },
      (error: unknown) => {
        if (active) setResult({ key, nonce, error: describeError(error) });
      },
    );
    return () => {
      active = false;
    };
  }, [key, nonce]);

  const reload = useCallback(() => setNonce((value) => value + 1), []);
  const sameResource = result !== null && result.key === key;
  const fresh = sameResource && result.nonce === nonce;
  return {
    data: sameResource ? result.data : undefined,
    error: fresh ? result.error : undefined,
    loading: key !== null && !fresh,
    reload,
  };
}
