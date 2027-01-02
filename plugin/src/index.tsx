import { addEventListener, callable, definePlugin, removeEventListener, toaster } from "@decky/api";
import {
  ButtonItem, ConfirmModal, DialogBody, DialogButton, DialogHeader, Dropdown, DropdownItem, Field, Focusable, ModalRoot, Navigation, PanelSection, PanelSectionRow,
  SliderField, TextField, ToggleField, showModal, staticClasses,
} from "@decky/ui";
import { QRCodeSVG } from "qrcode.react";
import { useEffect, useRef, useState } from "react";
import { CLAUDE_CODE, PHONE_SIGN_IN } from "./features";
import * as hands from "./hands";
import { type Update, closeOldPage, install } from "./update";

type State = "missing" | "incomplete" | "off" | "waking" | "awake" | "failed";
type Texts = Record<string, string>;
type About = {
  ui: Texts;
  settings: Record<string, string>;
  locale?: string;
  options: Record<string, { id: string; name: string }[]>;
  sliders?: string[];
  switches?: string[];
};
type Limit = { used: number; resets: number };
type Account = { installed: boolean; signed_in: boolean; who?: string; plan?: string; limits?: Record<string, Limit> };
type SetupEvent =
  | { event: "part"; name: string; note: string; done: number; all: number }
  | { event: "done" }
  | { event: "failed"; text: string; reason: string };
type LoginDone = { ok: boolean; text: string; wakes?: boolean };
type LoginState = { running: boolean; links?: { deck: string; phone: string }; problem?: { text: string }; done?: LoginDone };

const getState = callable<[], State>("state");
const describe = callable<[], About | null>("describe");
const turn = callable<[on: boolean], State>("switch");
const change = callable<[name: string, value: string], About | null>("change");
const getTexts = callable<[language: string], Texts>("texts");
const setUp = callable<[language: string], void>("setup");
const getProgress = callable<[], SetupEvent | null>("progress");
const installClaude = callable<[], string>("install_claude");
type Kind = "claude" | "anthropic" | "openai" | "own";
const KINDS: Kind[] = ["anthropic", "openai", "own", ...(CLAUDE_CODE ? (["claude"] as Kind[]) : [])];
const SMALL: Partial<Record<Kind, string>> = { anthropic: "Claude Haiku", openai: "GPT-6 Luna" };         // which one exactly is decided by which_brain.py
type Brain = { kind: Kind; address: string; model: string; place: string; last: { kind: Kind; address: string; model: string; small?: boolean | null; has_key: boolean }; sizes?: { pattern: string; largest: number } };
type Wish = { kind: Kind; address: string; model: string; small: boolean | null; key: string | null; phone?: boolean };
type Phone = { link?: string; got?: string; problem?: string };
const getBrain = callable<[], Brain>("brain");
const brainModels = callable<[wish: Wish], { models?: string[]; known?: boolean; problem?: string }>("brain_models");
const useBrain = callable<[wish: Wish], { problem?: string }>("use_brain");
const phoneStart = callable<[kind: string], void>("phone_key_start");
const phoneState = callable<[], Phone>("phone_key_state");
const phoneStop = callable<[], void>("phone_key_stop");
type Workshop = { address: string; device: string; problem?: string };
const getWorkshop = callable<[], Workshop>("workshop");
const connectWorkshop = callable<[typed: string], Workshop>("workshop_connect");
type Note = { id: number; text: string; game: string | null };
const getNotes = callable<[], Note[]>("notes");
const forget = callable<[which: string], Note[]>("forget");
const getUpdate = callable<[now: boolean], Update>("update");
const startTour = callable<[], boolean>("tour");
const getAccount = callable<[], Account>("account");
const loginStart = callable<[], void>("login_start");
const loginState = callable<[], LoginState>("login_state");
const loginCode = callable<[code: string], void>("login_code");
const logout = callable<[], boolean>("logout");
const loginStop = callable<[], void>("login_stop");
const handsDone = callable<[id: number, result: object | null, error: string], void>("hands_done");

/** Work from the brain that only Steam's own interface can do. It arrives even while the menu is closed. */
async function work(id: number, action: string, values: any) {
  try {
    const actions: Record<string, () => Promise<object>> = {
      read: hands.read,
      apply: () => hands.apply(values),
      start: () => hands.start(String(values.game_id)),
      stop: () => hands.stop(String(values.game), values.force === true, values.game_id && String(values.game_id)),
      launch_options: () => hands.launchOptions(values.appid, values.wanted, values.expected),
      open: () => hands.open(String(values.page)),
      plugins: hands.plugins,
      open_plugin: () => hands.openPlugin(String(values.name)),
    };
    if (!actions[action]) throw new Error(`unknown action ${action}`);
    await handsDone(id, await actions[action](), "");
  } catch (error) {
    console.error("Deck-o-Tron", error);
    await handsDone(id, null, String((error as Error)?.message ?? error));
  }
}

/** Anthropic's sign-in through the Claude Code CLI: in the Steam browser without a code, or with a phone and a code. */
function Login({ ui, closeModal, onDone }: { ui: Texts; closeModal?: () => void; onDone: () => void }) {
  const [links, setLinks] = useState<{ deck: string; phone: string }>();
  const [problem, setProblem] = useState("");
  const [result, setResult] = useState<{ ok: boolean; text: string }>();
  const [code, setCode] = useState("");
  const [round, setRound] = useState(0);

  useEffect(() => {
    let open = true;
    const look = async () => {
      const now = await loginState();
      if (!open) return;
      if (now.links) setLinks(now.links);
      setProblem(now.problem?.text ?? "");
      if (now.done || !now.running) {        // not running and no word: the plugin was updated meanwhile
        setResult(now.done ?? { ok: false, text: "" });
        if (now.done?.ok) onDone();
      } else setTimeout(look, 500);
    };
    setLinks(undefined); setProblem(""); setResult(undefined); setCode("");
    loginStart().then(look, (error) => open && setResult({ ok: false, text: String(error) }));
    return () => { open = false; };
  }, [round]);

  const close = () => { loginStop(); closeModal?.(); };
  // The window would lie over the browser, and closing it by hand ends the sign-in. So it goes by itself, and the CLI goes on waiting.
  const toBrowser = (link: string) => { closeModal?.(); Navigation.CloseSideMenus(); Navigation.NavigateToExternalWeb(link); };
  return (
    <ModalRoot onCancel={close} onEscKeypress={close}>
      <DialogHeader>{ui.login_title}</DialogHeader>
      <DialogBody>
        {result ? (
          <>
            <Field label={result.ok ? ui.login_done : ui.login_failed} description={result.ok ? undefined : result.text} />
            {!result.ok && <DialogButton onClick={() => setRound(round + 1)}>{ui.login_retry}</DialogButton>}
          </>
        ) : !links ? (
          <Field label={ui.login_wait} />
        ) : !links.deck && !PHONE_SIGN_IN ? (
          <Field label={ui.login_failed} />
        ) : (
          <Focusable style={{ display: "flex", gap: "28px" }}>
            {links.deck && (
              <Focusable style={{ flex: 1 }}>
                <DialogButton onClick={() => toBrowser(links.deck)}>{ui.login_deck}</DialogButton>
                <p>{ui.login_deck_hint}</p>
              </Focusable>
            )}
            {PHONE_SIGN_IN && <Focusable style={{ flex: 1.3 }}>
              <div style={{ display: "flex", gap: "14px" }}>
                <div style={{ background: "#fff", padding: "10px", lineHeight: 0, borderRadius: "4px", alignSelf: "flex-start" }}>
                  <QRCodeSVG value={links.phone} size={150} level="M" />
                </div>
                <div><b>{ui.login_phone}</b><p>{ui.login_phone_hint}</p></div>
              </div>
              <TextField label={ui.login_code} value={code} description={problem} onChange={(e) => setCode(e.target.value)} />
              <DialogButton disabled={!code.trim()} onClick={() => { setProblem(""); loginCode(code); }}>{ui.login_send}</DialogButton>
            </Focusable>}
          </Focusable>
        )}
        <p style={{ opacity: 0.6, fontSize: "12px" }}>{ui.login_privacy}</p>
        <DialogButton onClick={close}>{ui.close}</DialogButton>
      </DialogBody>
    </ModalRoot>
  );
}

/** A time today, or weekday and time. */
function when(seconds: number, locale?: string): string {
  const time = new Date(seconds * 1000);
  const today = time.toDateString() === new Date().toDateString();
  return time.toLocaleString(locale, { ...(today ? {} : { weekday: "short" }), hour: "2-digit", minute: "2-digit" });
}

/** A bar over the full width of the menu. Steam's own bar stands beside its label and is too wide for it. */
function Bar({ share, text, warn = false }: { share: number; text: string; warn?: boolean }) {
  return (
    <div>
      <div style={{ height: "6px", margin: "4px 0 6px", borderRadius: "3px", overflow: "hidden", background: "rgba(255, 255, 255, 0.15)" }}>
        <div style={{ height: "100%", width: `${Math.min(100, 100 * share)}%`, background: warn ? "#ff8a3d" : "#1a9fff" }} />
      </div>
      {text}
    </div>
  );
}

function Used({ limit, text, locale }: { limit: Limit; text: string; locale?: string }) {
  const said = text.replace("{used}", String(Math.round(limit.used * 100))).replace("{time}", when(limit.resets, locale));
  return <Bar share={limit.used} text={said} warn={limit.used >= 0.8} />;
}

/** The first thing a new user sees: what will be loaded, one button, and how far it is. */
function Setup({ fresh }: { fresh: boolean }) {
  const [ui, setUi] = useState<Texts>();
  const [language, setLanguage] = useState("");
  const [event, setEvent] = useState<SetupEvent | null>(null);
  const running = event?.event === "part";

  useEffect(() => {
    hands.language().then((l) => { setLanguage(l); getTexts(l).then(setUi); });
    const look = () => { getProgress().then((e) => e && setEvent(e)); };
    look();
    const timer = setInterval(look, 1000);        // asked for, because the page of a replaced plugin gets no events
    return () => clearInterval(timer);
  }, []);

  if (!ui) return <PanelSection />;
  const problem = event?.event === "failed" ? ui[`setup_${event.reason}`] ?? `${ui.setup_failed} ${event.text}` : "";
  return (
    <PanelSection>
      {fresh && <PanelSectionRow><Field description={ui.setup_welcome} focusable /></PanelSectionRow>}
      {running ? (
        <PanelSectionRow>
          <Field label={ui.setup_running} focusable description={
            <Bar share={event.all ? event.done / event.all : 0} text={`${Math.round(event.done / 1e6)} / ${Math.round(event.all / 1e6)} MB. ${ui.setup_close}`} />
          } />
        </PanelSectionRow>
      ) : (
        <>
          <PanelSectionRow><Field description={problem || ui.setup_what} focusable /></PanelSectionRow>
          <PanelSectionRow>
            <ButtonItem layout="below" onClick={() => { setEvent({ event: "part", name: "", note: "", done: 0, all: 0 }); setUp(language); }}>
              {fresh && !problem ? ui.setup : ui.setup_again}
            </ButtonItem>
          </PanelSectionRow>
          <PanelSectionRow><Field description={ui.plugin_privacy.split("{place}").join(ui.brain_somebody)} focusable /></PanelSectionRow>
        </>
      )}
    </PanelSection>
  );
}

/** One note. The first press asks, the second deletes; without a second one it is as before. */
function OneNote({ note, sure, remove }: { note: Note; sure: string; remove: () => void }) {
  const [asked, setAsked] = useState(false);
  useEffect(() => {
    if (!asked) return;
    const timer = setTimeout(() => setAsked(false), 3000);
    return () => clearTimeout(timer);
  }, [asked]);
  return (
    <Focusable style={{ display: "flex", alignItems: "center", gap: "8px", padding: "4px 0" }}>
      <div style={{ flex: 1, minWidth: 0, overflowWrap: "anywhere" }}>{note.text}</div>
      <DialogButton style={{ width: asked ? "72px" : "40px", minWidth: 0, padding: "8px 0", flexShrink: 0 }}
                    onClick={() => (asked ? remove() : setAsked(true))}>{asked ? sure : "✕"}</DialogButton>
    </Focusable>
  );
}

/** What the user has asked it to remember: about them first, then game by game. */
function Memory({ ui }: { ui: Texts }) {
  const [notes, setNotes] = useState<Note[]>();
  useEffect(() => { getNotes().then(setNotes); }, []);
  if (!notes || !ui.memory) return null;
  const about = [...new Set(notes.map((n) => n.game))].sort((a, b) => (a === null ? -1 : b === null ? 1 : a.localeCompare(b)));
  return (
    <PanelSection title={ui.memory}>
      {!notes.length && <PanelSectionRow><Field description={ui.memory_empty} focusable /></PanelSectionRow>}
      {about.map((game) => (
        <PanelSectionRow key={game ?? ""}>
          <div style={{ opacity: 0.6, fontSize: "12px", marginTop: "8px" }}>{game ?? ui.memory_user}</div>
          {notes.filter((n) => n.game === game).map((note) => (
            <OneNote key={note.id} note={note} sure={ui.memory_sure} remove={() => forget(String(note.id)).then(setNotes)} />
          ))}
        </PanelSectionRow>
      ))}
      {notes.length > 1 && (
        <PanelSectionRow>
          <ButtonItem layout="below" onClick={() => showModal(
            <ConfirmModal strTitle={ui.memory_all} strDescription={ui.memory_all_what} strOKButtonText={ui.memory_all} strCancelButtonText={ui.close}
                          onOK={() => { forget("all").then(setNotes); }} />)}>{ui.memory_all}</ButtonItem>
        </PanelSectionRow>
      )}
    </PanelSection>
  );
}

/** The key: with the phone, because it is long, or typed. It never comes into this page if it came from the phone, only its last letters do. */
function Key({ ui, kind, kept, value, phone, onType, onPhone }: { ui: Texts; kind: Kind; kept: boolean; value: string; phone: Phone; onType: (key: string) => void; onPhone: (phone: Phone) => void }) {
  const waiting = useRef(false);
  useEffect(() => () => { waiting.current = false; }, []);
  const begin = async () => {
    onType("");
    waiting.current = true;
    await phoneStart(kind);
    const look = async () => {
      if (!waiting.current) return;
      const now = await phoneState();
      if (!waiting.current) return;
      onPhone(now);
      if (now.got || now.problem) waiting.current = false; else setTimeout(look, 700);
    };
    look();
  };
  return (
    <>
      {phone.link ? (
        <div style={{ display: "flex", gap: "16px", alignItems: "center", margin: "8px 0" }}>
          <div style={{ background: "#fff", padding: "10px", lineHeight: 0, borderRadius: "4px" }}><QRCodeSVG value={phone.link} size={230} level="L" /></div>
          <div style={{ flex: 1 }}>
            <p>{ui.phone_scan}</p>
            <DialogButton onClick={() => { waiting.current = false; phoneStop(); onPhone({}); }}>{ui.phone_not}</DialogButton>
          </div>
        </div>
      ) : (
        <Field label={ui.brain_key} description={phone.got ? ui.brain_key_got.replace("{end}", phone.got) : phone.problem ? ui[phone.problem] ?? phone.problem : kept ? ui.brain_key_kept : ui.brain_key_hint}>
          <DialogButton onClick={begin}>{ui.phone_enter}</DialogButton>
        </Field>
      )}
      {!phone.link && !phone.got && <TextField label={ui.brain_key} bIsPassword value={value} onChange={(e) => onType(e.target.value)} />}
    </>
  );
}

/** Whether the name of a model says that it is a small one. The rule comes from small.py, so there is only one. */
const smallByName = (model: string, sizes: Brain["sizes"]) => {
  const found = sizes ? [...model.toLowerCase().matchAll(new RegExp(sizes.pattern, "g"))].map((hit) => Number(hit[1])) : [];
  return found.length > 0 && Math.max(...found) <= sizes!.largest;
};

/** Choose who thinks. The key goes to our program and is never sent back. */
function BrainWindow({ ui, brain, closeModal, onDone }: { ui: Texts; brain: Brain; closeModal?: () => void; onDone: () => void }) {
  const [kind, setKind] = useState<Kind>(KINDS.includes(brain.kind) ? brain.kind : KINDS[0]);
  const [address, setAddress] = useState(brain.last.kind === "own" ? brain.last.address : "");
  const [key, setKey] = useState("");
  const again = brain.last.kind === "own" && brain.kind === "own";
  const [model, nameModel] = useState(again ? brain.last.model : "");
  const [little, setLittle] = useState<boolean | null>(again ? brain.last.small ?? null : null);          // null: nobody has touched the switch, the name tells
  const setModel = (name: string) => { if (name !== model) setLittle(null); nameModel(name); };          // what was said about one model is not true of the next
  const [models, setModels] = useState<string[]>([]);
  const [known, setKnown] = useState(false);
  const [problem, setProblem] = useState("");
  const [busy, setBusy] = useState(false);
  const [phone, setPhone] = useState<Phone>({});
  const [free, setFree] = useState(false);          // the choice of the model, which nobody needs with a provider that bills
  useEffect(() => () => { phoneStop(); }, []);
  const small = SMALL[kind];
  const kept = brain.last.has_key && kind === brain.last.kind && (kind !== "own" || address === brain.last.address);
  const wish: Wish = { kind, address, model, small: kind === "own" ? little : null, key: key || (kept ? null : ""), ...(phone.got ? { phone: true } : {}) };
  const host = kind === "openai" ? "OpenAI" : kind === "anthropic" ? "Anthropic" : address.replace(/^https?:\/\//, "").split(/[/:]/)[0] || "…";

  const run = async (job: () => Promise<{ problem?: string }>) => {
    setBusy(true);
    const told = await job().catch(() => ({ problem: "brain_unreached" }));
    setProblem(told.problem ? ui[told.problem] ?? told.problem : "");
    setBusy(false);
    return !told.problem;
  };
  const use = async () => { if (await run(() => useBrain(wish))) { onDone(); closeModal?.(); } };
  // The phone says that the key has arrived, so nobody expects one more button here. A refused key leaves the window open, with the reason and the way to a new code.
  useEffect(() => { if (phone.got && small && !free) use().then(() => { setPhone({}); }); }, [phone.got]);
  const other = (next: Kind) => { setKind(next); setModels([]); setProblem(""); setKey(""); setModel(next === brain.last.kind && next === "own" ? brain.last.model : ""); setFree(false); setPhone({}); phoneStop(); };
  return (
    <ModalRoot onCancel={closeModal} onEscKeypress={closeModal}>
      <DialogHeader>{ui.brain_change}</DialogHeader>
      <DialogBody>
        <Field label={ui.brain_kind}>
          <Dropdown rgOptions={KINDS.map((k) => ({ data: k, label: ui[`brain_${k}`] }))} selectedOption={kind}
                    onChange={(o) => other(o.data)} />
        </Field>
        {kind === "own" && <TextField label={ui.brain_address} description={ui.brain_address_hint} value={address} onChange={(e) => { setAddress(e.target.value); setModels([]); }} />}
        {kind !== "claude" && (
          <>
            <Key key={kind} ui={ui} kind={kind} kept={kept} value={key} phone={phone} onType={setKey} onPhone={setPhone} />
            {small && !free ? (
              <Field label={ui.brain_model} description={(kind === "openai" ? ui.brain_untried : ui.brain_small).replace("{model}", small)}>
                <DialogButton onClick={() => setFree(true)}>{ui.brain_other}</DialogButton>
              </Field>
            ) : (
              <>
                {small && <p style={{ color: "#ff8a3d" }}>{ui.brain_dear.replace("{model}", SMALL.anthropic!)}</p>}
                <TextField label={ui.brain_model} value={model} onChange={(e) => setModel(e.target.value)} />
                {models.length > 0 && (
                  <Field label={known ? ui.brain_known : ui.brain_found} childrenLayout="below">
                    <Dropdown rgOptions={models.map((m) => ({ data: m, label: m }))} selectedOption={model} onChange={(o) => setModel(o.data)} />
                  </Field>
                )}
                <DialogButton disabled={busy || (kind === "own" && !address.trim())} onClick={() => run(async () => {
                  const told = await brainModels(wish);
                  if (told.models) { setModels(told.models); setKnown(!!told.known); if (!model.trim()) setModel(told.models[0] ?? ""); }
                  return told;
                })}>{ui.brain_look}</DialogButton>
                {kind === "own" && <ToggleField label={ui.brain_little} description={ui.brain_little_what} checked={little ?? smallByName(model, brain.sizes)} onChange={setLittle} />}
              </>
            )}
            <p style={{ fontSize: "13px" }}>{ui.brain_what.replace("{where}", host)}</p>
          </>
        )}
        {problem && <p style={{ color: "#ff8a3d" }}>{problem}</p>}
        <Focusable style={{ display: "flex", gap: "10px", marginTop: "12px" }}>
          <DialogButton disabled={busy || (kind === "own" && !model.trim()) || (small !== undefined && !key.trim() && !kept && !phone.got)}
                        onClick={use}>{ui.brain_use}</DialogButton>
          <DialogButton onClick={closeModal}>{ui.close}</DialogButton>
        </Focusable>
      </DialogBody>
    </ModalRoot>
  );
}

/** Type address and code of the computer that gets the record. */
function WorkshopWindow({ ui, closeModal, onDone }: { ui: Texts; closeModal?: () => void; onDone: () => void }) {
  const [typed, setTyped] = useState("");
  const [problem, setProblem] = useState("");
  const [busy, setBusy] = useState(false);
  return (
    <ModalRoot onCancel={closeModal} onEscKeypress={closeModal}>
      <DialogHeader>{ui.workshop}</DialogHeader>
      <DialogBody>
        <TextField label={ui.workshop_field} description={ui.workshop_hint} value={typed} onChange={(e) => setTyped(e.target.value)} />
        {problem && <p style={{ color: "#ff8a3d" }}>{ui[problem] ?? problem}</p>}
        <Focusable style={{ display: "flex", gap: "10px", marginTop: "12px" }}>
          <DialogButton disabled={busy || !typed.trim()} onClick={async () => {
            setBusy(true);
            const told = await connectWorkshop(typed);
            setBusy(false);
            setProblem(told.problem ?? "");
            if (!told.problem) { onDone(); closeModal?.(); }
          }}>{ui.workshop_connect}</DialogButton>
          <DialogButton onClick={closeModal}>{ui.close}</DialogButton>
        </Focusable>
      </DialogBody>
    </ModalRoot>
  );
}

/** Only in the developer mode: where the record goes. */
function WorkshopPanel({ ui, onChange }: { ui: Texts; onChange: () => void }) {
  const [now, setNow] = useState<Workshop>();
  const refresh = () => { getWorkshop().then(setNow); onChange(); };
  useEffect(() => { getWorkshop().then(setNow); }, []);
  if (!now || !ui.workshop) return null;
  return (
    <PanelSection title={ui.workshop}>
      <PanelSectionRow><Field label={now.address || ui.workshop_none} description={now.address ? ui.workshop_on.replace("{device}", now.device) : undefined} focusable /></PanelSectionRow>
      <PanelSectionRow>
        <ButtonItem layout="below" onClick={() => (now.address ? connectWorkshop("").then(refresh) : showModal(<WorkshopWindow ui={ui} onDone={refresh} />))}>
          {now.address ? ui.workshop_leave : ui.workshop_connect}
        </ButtonItem>
      </PanelSectionRow>
    </PanelSection>
  );
}

/** Which version runs, whether there is a newer one, and the button for either. */
function Version({ ui, update, check }: { ui: Texts; update: Update; check: () => Promise<void> }) {
  const [asking, setAsking] = useState(false);
  const [asked, setAsked] = useState(false);
  const said = !asked || asking ? "" : update.reached ? ui.update_none : update.from ? ui.workshop_unreached : ui.update_unreached;
  return (
    <PanelSection title={ui.update}>
      <PanelSectionRow>
        <Field label={`Version ${update.installed}${update.from ? ` · ${update.from}` : ""}`} focusable
               description={update.new ? ui.update_new?.replace("{version}", update.new.version) : said || undefined} />
      </PanelSectionRow>
      <PanelSectionRow>
        <ButtonItem layout="below" disabled={asking} onClick={async () => {
          if (update.new) return install(update.new);
          setAsking(true);
          await check();
          setAsked(true);
          setAsking(false);
        }}>{update.new ? ui.update_install : ui.update_check}</ButtonItem>
      </PanelSectionRow>
    </PanelSection>
  );
}

/** One setting: a slider for numbers, a list for everything else. */
function Setting({ name, about, set }: { name: string; about: About; set: (value: string) => void }) {
  const options = about.options[name];
  const label = about.ui[`setting_${name}`];
  const [value, setValue] = useState(about.settings[name]);
  const waiting = useRef<ReturnType<typeof setTimeout>>(undefined);
  useEffect(() => setValue(about.settings[name]), [about.settings[name]]);

  if (about.sliders?.includes(name)) {
    const numbers = options.map((o) => Number(o.id));
    return (
      <SliderField
        label={label}
        value={Number(value)}
        min={numbers[0]}
        max={numbers[numbers.length - 1]}
        step={numbers[1] - numbers[0]}
        valueSuffix=" %"
        showValue
        onChange={(n) => {                 // tell the program only where the slider comes to rest
          setValue(String(n));
          clearTimeout(waiting.current);
          waiting.current = setTimeout(() => set(String(n)), 400);
        }}
      />
    );
  }
  if (about.switches?.includes(name))
    return <ToggleField label={label} description={about.ui[`setting_${name}_what`]} checked={value === "on"} onChange={(on) => { setValue(on ? "on" : "off"); set(on ? "on" : "off"); }} />;
  return (
    <DropdownItem
      label={label}
      rgOptions={options.map((o) => ({ data: o.id, label: o.name }))}
      selectedOption={value}
      onChange={(o) => set(o.data)}
    />
  );
}

function Content() {
  const [state, setState] = useState<State>();
  const [about, setAbout] = useState<About | null>(null);
  const [account, setAccount] = useState<Account>();
  const [busy, setBusy] = useState(false);
  const [claude, setClaude] = useState("");      // "running", or why the installation failed
  const [update, setUpdate] = useState<Update>();
  const [brain, setBrain] = useState<Brain>();
  const switching = useRef(false);        // an answer from before the switch must not undo it on screen

  const refreshAccount = () => { getAccount().then(setAccount); };
  const refreshBrain = () => { getBrain().then(setBrain); describe().then((a) => a && setAbout(a)); refreshAccount(); };
  const checkUpdate = (now: boolean) => getUpdate(now).then(setUpdate);
  useEffect(() => {
    let open = true;
    let timer: ReturnType<typeof setTimeout>;
    const look = async () => {
      const now = await getState();
      if (!open) return;
      if (!switching.current) setState(now);
      timer = setTimeout(look, 1000);
    };
    look();
    return () => { open = false; clearTimeout(timer); };
  }, []);

  const complete = state !== undefined && state !== "missing" && state !== "incomplete";
  useEffect(() => { if (complete) { describe().then(setAbout); getBrain().then(setBrain); refreshAccount(); checkUpdate(false); } }, [complete]);       // right after setup
  if (state && !complete) return <Setup fresh={state === "missing"} />;
  if (!state || !about) return <PanelSection />;

  const { ui, settings, options } = about;
  const on = state === "awake" || state === "waking";
  // Nothing chosen yet. Whoever has set up Claude Code by hand has chosen: it is not offered here, but it is not hidden either.
  const nobody = brain !== undefined && !KINDS.includes(brain.kind) && !(brain.kind === "claude" && account?.signed_in);
  const claude_thinks = CLAUDE_CODE && (!brain || brain.kind === "claude");
  const by_hand = !CLAUDE_CODE && brain?.kind === "claude";
  const signedOut = claude_thinks && account !== undefined && !account.signed_in;
  const version = update && <Version ui={ui} update={update} check={() => checkUpdate(true)} />;
  const brains = brain && ui.brain_title && (
      <PanelSection title={ui.brain_title}>
        <PanelSectionRow>
          <Field label={nobody ? ui.brain_none : ui[`brain_${brain.kind}`]} focusable
                 description={claude_thinks || by_hand || nobody ? undefined : ui.brain_now.replace("{model}", brain.model)} />
        </PanelSectionRow>
        <PanelSectionRow>
          <ButtonItem layout="below" onClick={() => showModal(<BrainWindow ui={ui} brain={brain} onDone={refreshBrain} />)}>{nobody ? ui.brain_choose : ui.brain_change}</ButtonItem>
        </PanelSectionRow>
        {!claude_thinks && !nobody && <PanelSectionRow><Field description={ui.plugin_privacy} focusable /></PanelSectionRow>}
      </PanelSection>
    );
  return (
    <>
      {update?.new && version /* a new version stands first, else this is the last thing in the menu */}
      <PanelSection>
        <PanelSectionRow>
          <ToggleField
            label={ui[`plugin_${state}`]}
            description={state === "awake" ? ui.plugin_talk.replace("{button}", settings.button) : nobody ? ui.brain_first : signedOut ? ui.plugin_first : undefined}
            checked={on}
            disabled={busy || ((signedOut || nobody) && !on)}
            onChange={async (wanted) => {
              switching.current = true;
              setBusy(true);
              setState(wanted ? "waking" : "off");
              setState(await turn(wanted));
              switching.current = false;
              setBusy(false);
            }}
          />
        </PanelSectionRow>
        {state === "awake" && (
          <PanelSectionRow>
            <ButtonItem layout="below" onClick={async () => { 
              if (await startTour()) Navigation.CloseSideMenus();
              else toaster.toast({ title: "Deck-o-Tron", body: ui.tour_failed });
            }}>{ui.tour}</ButtonItem>
          </PanelSectionRow>
        )}
      </PanelSection>
      {nobody && brains /* without one nothing else matters */}
      <PanelSection title={ui.plugin_settings}>
        {/* whatever the program offers, so that new settings need no new plugin */}
        {Object.keys(options).map((name) => (
          <PanelSectionRow key={name}>
            <Setting name={name} about={about} set={async (value) => setAbout((await change(name, value)) ?? about)} />
          </PanelSectionRow>
        ))}
      </PanelSection>
      {settings.trace === "on" && <WorkshopPanel ui={ui} onChange={() => checkUpdate(false)} />}
      <Memory ui={ui} />
      {!nobody && brains}
      {account && claude_thinks && (
        <PanelSection title={ui.account}>
          <PanelSectionRow>
            <Field
              label={!account.installed ? ui.account_missing : account.signed_in ? ui.account_in : ui.account_out}
              description={account.signed_in ? [account.who, account.plan].filter(Boolean).join(" · ") : undefined}
              focusable
            />
          </PanelSectionRow>
          {/* as of the last answer; nothing is asked for this */}
          {account.signed_in && Object.entries(account.limits ?? {}).map(([name, limit]) => (
            <PanelSectionRow key={name}>
              <Field label={ui[`limit_${name}`]} description={<Used limit={limit} text={ui.limit_used} locale={about.locale} />} focusable />
            </PanelSectionRow>
          ))}
          {!account.installed && (
            <>
              <PanelSectionRow><Field description={claude && claude !== "running" ? `${ui.setup_failed} ${claude}` : ui.claude_what} focusable /></PanelSectionRow>
              <PanelSectionRow>
                <ButtonItem layout="below" disabled={claude === "running"} onClick={async () => {
                  setClaude("running");
                  setClaude(await installClaude());
                  refreshAccount();
                }}>{claude === "running" ? ui.claude_running : ui.claude_install}</ButtonItem>
              </PanelSectionRow>
            </>
          )}
          {account.installed && (
            <PanelSectionRow>
              <ButtonItem layout="below" onClick={() => showModal(<Login ui={ui} onDone={refreshAccount} />)}>
                {account.signed_in ? ui.login_again : ui.login}
              </ButtonItem>
            </PanelSectionRow>
          )}
          {account.signed_in && (
            <PanelSectionRow>
              <ButtonItem layout="below" onClick={() => showModal(
                <ConfirmModal strTitle={ui.logout} strDescription={ui.logout_what} strOKButtonText={ui.logout} strCancelButtonText={ui.close} onOK={async () => {
                  if (!(await logout())) toaster.toast({ title: "Deck-o-Tron", body: ui.logout_failed });
                  refreshAccount();
                }} />)}>{ui.logout}</ButtonItem>
            </PanelSectionRow>
          )}
          <PanelSectionRow>
            <Field description={ui.plugin_privacy} focusable />
          </PanelSectionRow>
        </PanelSection>
      )}
      {!update?.new && version}
    </>
  );
}

const Eyes = () => (
  <svg viewBox="0 0 24 24" width="1em" height="1em" fill="currentColor">
    <rect x="3" y="5" width="7" height="14" rx="2" />
    <rect x="14" y="5" width="7" height="14" rx="2" />
  </svg>
);

export default definePlugin(() => {
  // The sign-in window may be closed while the Steam browser is in front, so the result is announced here as well.
  const listener = addEventListener<[LoginDone]>("login", async (e) => {
    const ui = (await describe())?.ui;
    if (ui) toaster.toast({ title: ui.login_title, body: !e.ok ? ui.login_failed : e.wakes ? ui.login_done_wakes : ui.login_done_next, onClick: () => Navigation.OpenQuickAccessMenu() });
  });
  // The menu may be closed during a download of 1 GB. An update without a download says nothing.
  let loading = false;
  const setup = addEventListener<[SetupEvent]>("setup", async (e) => {
    if (e.event === "part") { loading = true; return; }
    if (!loading) return;
    loading = false;
    const ui = await getTexts(await hands.language());
    toaster.toast({ title: "Deck-o-Tron", body: e.event === "done" ? ui.setup_done : ui.setup_stopped, onClick: () => Navigation.OpenQuickAccessMenu() });
  });
  const worker = addEventListener<[id: number, action: string, values: any]>("hands", work);
  return {
    name: "Deck-o-Tron",
    titleView: <div className={staticClasses.Title}>Deck-o-Tron</div>,
    content: <Content />,
    icon: <Eyes />,
    onDismount: () => {
      removeEventListener("login", listener);
      removeEventListener("setup", setup);
      removeEventListener("hands", worker);
      closeOldPage();
    },
  };
});
