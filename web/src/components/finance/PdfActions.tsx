"use client";

import { describeError } from "@gymnexus/api-client";
import { useEffect, useRef, useState } from "react";

import { Button } from "@/components/ui";
import { saveBlob } from "@/lib/finance";

/**
 * Preview, download and print a PDF fetched with the user's credentials. The PDF is loaded
 * as a Blob (the API needs the bearer token) and shown in an in-page frame, which avoids
 * pop-up blockers and keeps the document out of browser history.
 */
export function PdfActions({ load, filename, label }: {
  load: () => Promise<Blob>;
  filename: string;
  label: string;
}) {
  const [url, setUrl] = useState<string | null>(null);
  const [busy, setBusy] = useState<"preview" | "download" | "print" | null>(null);
  const [error, setError] = useState<string | null>(null);
  const frame = useRef<HTMLIFrameElement>(null);
  const printWhenLoaded = useRef(false);

  useEffect(() => () => {
    if (url) URL.revokeObjectURL(url);
  }, [url]);

  async function getUrl(): Promise<{ url: string; blob?: Blob }> {
    if (url) return { url };
    const blob = await load();
    const created = URL.createObjectURL(blob);
    setUrl(created);
    return { url: created, blob };
  }

  async function run(kind: "preview" | "download" | "print") {
    setBusy(kind);
    setError(null);
    try {
      if (kind === "download") {
        saveBlob(await load(), filename);
      } else {
        const result = await getUrl();
        if (kind === "print") {
          if (result.blob) printWhenLoaded.current = true; // frame is mounting
          else frame.current?.contentWindow?.print();
        }
      }
    } catch (err) {
      setError(describeError(err));
    } finally {
      setBusy(null);
    }
  }

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap gap-2">
        <Button variant="secondary" loading={busy === "preview"} onClick={() => void run("preview")}>
          View {label}
        </Button>
        <Button variant="secondary" loading={busy === "download"} onClick={() => void run("download")}>
          Download PDF
        </Button>
        <Button variant="ghost" loading={busy === "print"} onClick={() => void run("print")}>
          Print
        </Button>
        {url && (
          <Button variant="ghost" onClick={() => setUrl(null)}>
            Close preview
          </Button>
        )}
      </div>
      {error && <p role="alert" className="text-sm text-red-600">{error}</p>}
      {url && (
        <iframe ref={frame} src={url} title={`${label} preview`}
          onLoad={() => {
            if (printWhenLoaded.current) {
              printWhenLoaded.current = false;
              frame.current?.contentWindow?.print();
            }
          }}
          className="h-[70vh] w-full rounded-lg border border-zinc-200 bg-white dark:border-zinc-800" />
      )}
    </div>
  );
}
