import { BrandMark } from "@/components/AuthLayout";

import { HomeActions } from "./HomeActions";

const features = [
  { title: "Multi-gym ready", text: "Each gym's data is isolated, with access granted per gym and per role." },
  { title: "Your team, your rules", text: "Invite managers, receptionists and trainers with exactly the access they need." },
  { title: "Built for web and mobile", text: "One secure backend powers the dashboard and the mobile app." },
];

export default function HomePage() {
  return (
    <main className="flex flex-1 flex-col">
      <header className="mx-auto flex w-full max-w-5xl items-center justify-between px-6 py-6">
        <BrandMark />
      </header>
      <section className="mx-auto flex w-full max-w-5xl flex-1 flex-col justify-center px-6 py-16">
        <h1 className="max-w-2xl text-4xl font-bold tracking-tight sm:text-5xl">
          Run your gym from one place.
        </h1>
        <p className="mt-4 max-w-xl text-lg text-zinc-600 dark:text-zinc-400">
          GymNexus AI brings memberships, staff, payments and smart insights together for gym owners and
          their teams.
        </p>
        <div className="mt-8">
          <HomeActions />
        </div>
        <ul className="mt-16 grid gap-6 sm:grid-cols-3">
          {features.map((feature) => (
            <li key={feature.title} className="rounded-xl border border-zinc-200 bg-white p-5 dark:border-zinc-800 dark:bg-zinc-900">
              <h2 className="font-semibold">{feature.title}</h2>
              <p className="mt-2 text-sm text-zinc-600 dark:text-zinc-400">{feature.text}</p>
            </li>
          ))}
        </ul>
      </section>
    </main>
  );
}
