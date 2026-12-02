"use client";

import {
  AI_CHAT_FEATURES,
  describeError,
  type AiChatFeature,
  type AiMessage,
  type NutritionProfile,
} from "@gymnexus/api-client";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useEffect, useState } from "react";

import { AiNotice, Citations, ConsentRequired, useAiConsent } from "@/components/ai/AiShared";
import { Alert, Badge, Button, Card, FullPageSpinner, SelectField, TextAreaField, TextField, cx } from "@/components/ui";
import { api } from "@/lib/api";
import { useAuth } from "@/lib/auth/AuthProvider";
import { formatDate } from "@/lib/format";
import { useApiData } from "@/lib/use-api-data";

const STAFF_FEATURES: Record<string, readonly string[]> = {
  trainer_assistant: ["owner", "manager", "trainer"],
  business_intelligence: ["owner", "manager"],
};

export default function AiChatPage() {
  return (
    <Suspense fallback={<FullPageSpinner label="Loading chat…" />}>
      <ChatView />
    </Suspense>
  );
}

function ChatView() {
  const { activeMembership } = useAuth();
  const params = useSearchParams();
  const router = useRouter();
  const requested = params.get("feature") ?? "fitness_coach";
  const feature: AiChatFeature = requested in AI_CHAT_FEATURES ? (requested as AiChatFeature) : "fitness_coach";
  const selectedId = params.get("id");
  const { gymId, allowed, consent } = useAiConsent();
  const [archived, setArchived] = useState(false);
  const list = useApiData(allowed ? `ai-convs:${gymId}:${archived}` : null, () =>
    api.ai.conversations(gymId, { limit: 100, status: archived ? "archived" : "active" }),
  );
  const [error, setError] = useState<string | null>(null);

  if (!activeMembership) return null;
  const roles = STAFF_FEATURES[feature];
  if (!allowed || (roles && !roles.includes(activeMembership.role))) {
    return <Alert tone="warning">This AI assistant is not available for your role.</Alert>;
  }
  const conversations = (list.data?.items ?? []).filter((c) => c.feature === feature);
  const go = (id?: string) => router.push(`/dashboard/ai/chat?feature=${feature}${id ? `&id=${id}` : ""}`);

  async function startNew() {
    setError(null);
    try {
      const created = await api.ai.createConversation(gymId, feature);
      list.reload();
      go(created.id);
    } catch (err) {
      setError(describeError(err));
    }
  }

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h1 className="text-2xl font-bold tracking-tight">{AI_CHAT_FEATURES[feature].label}</h1>
        <div className="flex gap-2">
          {(Object.keys(AI_CHAT_FEATURES) as AiChatFeature[])
            .filter((f) => !STAFF_FEATURES[f] || STAFF_FEATURES[f]?.includes(activeMembership.role))
            .map((f) => (
              <Button key={f} variant={f === feature ? "primary" : "ghost"} onClick={() => router.push(`/dashboard/ai/chat?feature=${f}`)}>
                {AI_CHAT_FEATURES[f].label.replace("AI ", "")}
              </Button>
            ))}
        </div>
      </div>
      <ConsentRequired consent={consent.data} />
      {error && <Alert tone="error">{error}</Alert>}
      <div className="grid gap-4 lg:grid-cols-[18rem_1fr]">
        <Card title="Conversations" actions={<Button onClick={() => void startNew()} disabled={!consent.data?.ai_enabled}>New chat</Button>}>
          <label className="mb-2 flex items-center gap-2 text-xs text-zinc-500">
            <input type="checkbox" checked={archived} onChange={(e) => setArchived(e.target.checked)} /> Show archived
          </label>
          {list.loading && !list.data ? (
            <p className="text-sm text-zinc-500">Loading…</p>
          ) : list.error ? (
            <Alert tone="error">{list.error}</Alert>
          ) : conversations.length === 0 ? (
            <p className="text-sm text-zinc-500">No conversations yet.</p>
          ) : (
            <ul className="space-y-1">
              {conversations.map((c) => (
                <li key={c.id}>
                  <button type="button" onClick={() => go(c.id)} className={cx("w-full rounded-md px-2 py-1.5 text-left text-sm hover:bg-zinc-100 dark:hover:bg-zinc-800", c.id === selectedId && "bg-zinc-100 dark:bg-zinc-800")}>
                    <span className="block truncate">{c.title ?? "New conversation"}</span>
                    <span className="text-xs text-zinc-500">
                      {c.history_enabled ? formatDate(c.last_message_at ?? c.created_at) : `Temporary · deleted ${formatDate(c.expires_at)}`}
                    </span>
                  </button>
                </li>
              ))}
            </ul>
          )}
        </Card>
        <div className="space-y-4">
          {feature === "nutrition" && consent.data?.ai_enabled && <NutritionProfileCard gymId={gymId} personal={consent.data.personal_data_enabled} />}
          {selectedId ? (
            <Conversation gymId={gymId} conversationId={selectedId} onChanged={() => { list.reload(); }} onDeleted={() => { list.reload(); go(); }} />
          ) : (
            <Card><p className="text-sm text-zinc-500">Select a conversation or start a new chat.</p></Card>
          )}
        </div>
      </div>
    </div>
  );
}

function Conversation({ gymId, conversationId, onChanged, onDeleted }: {
  gymId: string;
  conversationId: string;
  onChanged: () => void;
  onDeleted: () => void;
}) {
  const detail = useApiData(`ai-conv:${conversationId}`, () => api.ai.conversation(gymId, conversationId));
  const [text, setText] = useState("");
  const [sending, setSending] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const pending = detail.data?.messages.some((m) => m.status === "reply_pending") ?? false;
  const reload = detail.reload;

  // Replies are generated in the background: poll while one is pending (bounded).
  useEffect(() => {
    if (!pending) return;
    let tries = 0;
    const timer = window.setInterval(() => {
      tries += 1;
      if (tries > 40) window.clearInterval(timer);
      else reload();
    }, 2500);
    return () => window.clearInterval(timer);
  }, [pending, reload]);

  if (detail.loading && !detail.data) return <FullPageSpinner label="Loading conversation…" />;
  if (detail.error && !detail.data) return <Alert tone="error">{detail.error}</Alert>;
  const conv = detail.data;
  if (!conv) return null;

  async function send() {
    if (!text.trim()) return;
    setSending(true);
    setError(null);
    try {
      await api.ai.sendMessage(gymId, conversationId, text.trim());
      setText("");
      reload();
      onChanged();
    } catch (err) {
      setError(describeError(err));
    } finally {
      setSending(false);
    }
  }

  async function act(action: "archive" | "reopen" | "delete") {
    setError(null);
    try {
      if (action === "delete") {
        if (!window.confirm("Delete this conversation?")) return;
        await api.ai.deleteConversation(gymId, conversationId);
        onDeleted();
      } else {
        await api.ai.setConversationStatus(gymId, conversationId, action === "archive" ? "archived" : "active");
        reload();
        onChanged();
      }
    } catch (err) {
      setError(describeError(err));
    }
  }

  return (
    <Card
      title={conv.title ?? "New conversation"}
      description={conv.history_enabled ? undefined : `Temporary chat: deleted automatically on ${formatDate(conv.expires_at)}.`}
      actions={
        <div className="flex gap-2">
          <Button variant="ghost" onClick={() => void act(conv.status === "active" ? "archive" : "reopen")}>
            {conv.status === "active" ? "Archive" : "Reopen"}
          </Button>
          <Button variant="ghost" onClick={() => void act("delete")}>Delete</Button>
        </div>
      }
    >
      <div className="space-y-3">
        {conv.messages.length === 0 && <p className="text-sm text-zinc-500">Ask your first question below.</p>}
        {conv.messages.map((m) => (
          <MessageBubble key={m.id} message={m} />
        ))}
        {pending && <p className="text-sm text-zinc-500">The assistant is preparing a reply…</p>}
        {error && <Alert tone="error">{error}</Alert>}
        {conv.status === "active" ? (
          <form className="space-y-2" onSubmit={(e) => { e.preventDefault(); void send(); }}>
            <TextAreaField name="your-message" label="Your message" value={text} onChange={(e) => setText(e.target.value)} rows={3} maxLength={8000} />
            <Button type="submit" loading={sending} disabled={!text.trim() || pending}>Send</Button>
          </form>
        ) : (
          <Alert tone="info">This conversation is archived and read-only.</Alert>
        )}
      </div>
    </Card>
  );
}

const SAFETY_LABELS: Record<string, string> = {
  medical: "Health topic",
  specialist: "Professional advice needed",
  unsafe: "Safety refusal",
  emergency: "Emergency guidance",
  eating_disorder: "Support guidance",
};

function MessageBubble({ message: m }: { message: AiMessage }) {
  const mine = m.role === "user";
  return (
    <div className={cx("rounded-lg px-3 py-2 text-sm", mine ? "ml-8 bg-emerald-50 dark:bg-emerald-950" : "mr-8 bg-zinc-50 dark:bg-zinc-800")}>
      {!mine && (
        <div className="mb-1 flex flex-wrap gap-1">
          <Badge tone="blue">AI-generated</Badge>
          {m.advice_type && <Badge tone={m.advice_type === "personalized" ? "green" : "neutral"}>{m.advice_type === "personalized" ? "Personalised" : "General advice"}</Badge>}
          {m.safety_level && SAFETY_LABELS[m.safety_level] && <Badge tone="amber">{SAFETY_LABELS[m.safety_level]}</Badge>}
        </div>
      )}
      <p className="whitespace-pre-wrap">{m.content}</p>
      {mine && m.status === "reply_failed" && <p className="mt-1 text-xs text-red-600">The assistant could not reply. Please try again later.</p>}
      <Citations citations={m.citations} />
      {!mine && m.disclaimer && <p className="mt-2 text-xs text-zinc-500">{m.disclaimer}</p>}
    </div>
  );
}

function NutritionProfileCard({ gymId, personal }: { gymId: string; personal: boolean }) {
  const profile = useApiData(`nutrition-profile:${gymId}`, () => api.ai.nutritionProfile(gymId));
  const [draft, setDraft] = useState<NutritionProfile | null>(null);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const p = draft ?? profile.data;
  if (!p) return null;
  const list = (value: string) => value.split(",").map((s) => s.trim()).filter(Boolean).slice(0, 10);

  async function save() {
    if (!p) return;
    setBusy(true);
    setMessage(null);
    try {
      const { updated_at: _ignored, ...body } = p;
      void _ignored;
      await api.ai.saveNutritionProfile(gymId, body);
      setDraft(null);
      profile.reload();
      setMessage("Saved.");
    } catch (err) {
      setMessage(describeError(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <Card title="My nutrition preferences" description={personal ? "Used by the assistant because you allowed use of your personal data." : "Saved privately. The assistant uses them only if you allow use of your personal data in AI settings."}>
      <AiNotice disclaimer="Only you can see these preferences - not trainers or gym staff. The assistant never assumes allergies or body weight; it asks." />
      <div className="mt-3 grid gap-3 sm:grid-cols-2">
        <SelectField name="goal" label="Goal" value={p.goal ?? ""} onChange={(e) => setDraft({ ...p, goal: (e.target.value || null) as NutritionProfile["goal"] })}
          options={[{ value: "", label: "Not set" }, { value: "muscle_building", label: "Muscle building" }, { value: "fat_loss", label: "Fat loss" }, { value: "general_fitness", label: "General fitness" }]} />
        <SelectField name="dietary-pattern" label="Dietary pattern" value={p.dietary_pattern ?? ""} onChange={(e) => setDraft({ ...p, dietary_pattern: (e.target.value || null) as NutritionProfile["dietary_pattern"] })}
          options={[{ value: "", label: "Not set" }, ...["omnivore", "vegetarian", "vegan", "pescatarian", "other"].map((v) => ({ value: v, label: v[0]?.toUpperCase() + v.slice(1) }))]} />
        <TextField name="allergies-comma-separated" label="Allergies (comma separated)" value={p.allergies.join(", ")} onChange={(e) => setDraft({ ...p, allergies: list(e.target.value) })} />
        <TextField name="restrictions-e-g-halal" label="Restrictions (e.g. halal)" value={p.restrictions.join(", ")} onChange={(e) => setDraft({ ...p, restrictions: list(e.target.value) })} />
        <TextField name="foods-to-avoid" label="Foods to avoid" value={p.dislikes.join(", ")} onChange={(e) => setDraft({ ...p, dislikes: list(e.target.value) })} />
        <TextField name="meals-per-day" label="Meals per day" type="number" min={1} max={8} value={p.meals_per_day ?? ""} onChange={(e) => setDraft({ ...p, meals_per_day: e.target.value ? Number(e.target.value) : null })} />
      </div>
      <div className="mt-3 flex items-center gap-3">
        <Button onClick={() => void save()} loading={busy} disabled={!draft}>Save preferences</Button>
        {message && <span className="text-sm text-zinc-500">{message}</span>}
      </div>
    </Card>
  );
}
