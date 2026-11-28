"use client";

import { describeError } from "@gymnexus/api-client";
import { useEffect, useRef, useState } from "react";

import { Button } from "@/components/ui";
import { api } from "@/lib/api";

const ACCEPTED = "image/jpeg,image/png,image/webp";
const MAX_BYTES = 2 * 1024 * 1024;

function initials(name: string): string {
  return name.split(/\s+/).filter(Boolean).slice(0, 2).map((part) => part[0]?.toUpperCase()).join("");
}

/** Photos require authentication, so they are fetched as blobs and shown via object URLs. */
export function MemberPhoto({ gymId, memberId, name, hasPhoto, version, editable, onChanged, kind = "member" }: {
  /** "trainer": `memberId` is a trainer profile id and the trainer photo endpoints are used. */
  kind?: "member" | "trainer";
  gymId: string;
  memberId: string;
  name: string;
  hasPhoto: boolean;
  version: string;
  editable: boolean;
  onChanged: () => void;
}) {
  const [url, setUrl] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const input = useRef<HTMLInputElement>(null);

  useEffect(() => {
    if (!hasPhoto) return;
    let objectUrl: string | null = null;
    let active = true;
    (kind === "trainer" ? api.trainers.photo(gymId, memberId) : api.members.photo(gymId, memberId)).then(
      (blob) => {
        if (!active) return;
        objectUrl = URL.createObjectURL(blob);
        setUrl(objectUrl);
      },
      () => undefined, // fall back to initials
    );
    return () => {
      active = false;
      if (objectUrl) URL.revokeObjectURL(objectUrl);
    };
  }, [gymId, memberId, hasPhoto, version, kind]);

  async function upload(file: File) {
    setError(null);
    if (file.size > MAX_BYTES) {
      setError("Photos must be 2 MB or smaller.");
      return;
    }
    setBusy(true);
    try {
      await (kind === "trainer"
        ? api.trainers.uploadPhoto(gymId, memberId, file, file.name)
        : api.members.uploadPhoto(gymId, memberId, file, file.name));
      onChanged();
    } catch (err) {
      setError(describeError(err));
    } finally {
      setBusy(false);
    }
  }

  async function remove() {
    setBusy(true);
    setError(null);
    try {
      await (kind === "trainer" ? api.trainers.deletePhoto(gymId, memberId) : api.members.removePhoto(gymId, memberId));
      setUrl(null);
      onChanged();
    } catch (err) {
      setError(describeError(err));
    } finally {
      setBusy(false);
    }
  }

  const showImage = hasPhoto && url;
  return (
    <div className="flex flex-col items-center gap-2">
      {showImage ? (
        // eslint-disable-next-line @next/next/no-img-element -- authenticated blob URL, not optimizable
        <img src={url} alt={`Photo of ${name}`} className="h-24 w-24 rounded-full object-cover" />
      ) : (
        <div aria-hidden="true"
          className="grid h-24 w-24 place-items-center rounded-full bg-emerald-100 text-2xl font-bold text-emerald-800 dark:bg-emerald-950 dark:text-emerald-300">
          {initials(name)}
        </div>
      )}
      {editable && (
        <div className="flex gap-2">
          <input ref={input} type="file" accept={ACCEPTED} className="sr-only" aria-label="Upload photo"
            onChange={(event) => {
              const file = event.target.files?.[0];
              event.target.value = "";
              if (file) void upload(file);
            }} />
          <Button variant="ghost" loading={busy} onClick={() => input.current?.click()}>
            {hasPhoto ? "Change photo" : "Add photo"}
          </Button>
          {hasPhoto && <Button variant="ghost" disabled={busy} onClick={() => void remove()}>Remove</Button>}
        </div>
      )}
      {error && <p role="alert" className="max-w-48 text-center text-xs text-red-600">{error}</p>}
    </div>
  );
}
