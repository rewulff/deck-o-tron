/**
 * The only place that touches Steam. Reads and changes performance settings of the running game, the same ones the Quick Access
 * Menu shows. Steam's internals can change with an update: everything is looked up by meaning, not by minified name,
 * and every change is read back. If something is missing, this throws and nothing is changed.
 *
 * Found on SteamOS with Steam's client of December 2026: numbers are the fields of Steam's own client settings message.
 */
import { Navigation, QuickAccessTab, findVar } from "@decky/ui";

const FIELDS = {
  frame_rate: ["gamescope_app_target_framerate", 21002],
  unlimited: ["gamescope_disable_framelimit", 21004],
  tdp_on: ["steamos_tdp_limit_enabled", 22001],
  tdp: ["steamos_tdp_limit", 22002],
} as const;
type Key = keyof typeof FIELDS;
export type Performance = { game: string | null; profile: boolean; frame_rate: number; unlimited: boolean; tdp_on: boolean; tdp: number };

const STEAM_UI = "769";
const steam = window as any;

/** One field of a protobuf message, as Steam expects it. */
export function encode(field: number, value: number | boolean): string {
  const bytes: number[] = [];
  for (let n of [field * 8, Number(value)]) {
    while (n > 127) { bytes.push((n % 128) | 128); n = Math.floor(n / 128); }
    bytes.push(n);
  }
  return btoa(String.fromCharCode(...bytes));
}

/** The language Steam is set to, as one of ours. */
export async function language(): Promise<string> {
  try {
    return (await steam.SteamClient.Settings.GetCurrentLanguage()) === "german" ? "de-DE" : "en-US";
  } catch {
    return "en-US";
  }
}

async function until(condition: () => boolean, ms = 2500): Promise<boolean> {
  for (let waited = 0; waited < ms; waited += 50) {
    if (condition()) return true;
    await new Promise((done) => setTimeout(done, 50));
  }
  return condition();
}

function store(): any {
  const found = steam.SystemPerfStore
    ?? findVar((v: any) => typeof v === "function" && typeof v.Get === "function" && !!v.prototype && "msgSettingsPerApp" in v.prototype)?.Get();
  if (!found) throw new Error("Steam's performance store was not found");
  return found;
}

function setting(key: Key): any {
  const value = steam.settingsStore?.clientSettings?.[FIELDS[key][0]];
  if (value === undefined) throw new Error(`Steam does not know ${FIELDS[key][0]}`);
  return value;
}

export async function read(): Promise<Performance> {
  const perf = store();
  await until(() => perf.nCurrentGameID !== undefined);
  // The performance store goes on naming a game for a while after it was closed; Steam's list of running games does not.
  const runs = steam.SteamUIStore?.RunningApps;
  const id = Array.isArray(runs) && runs.length === 0 ? STEAM_UI : String(perf.nCurrentGameID ?? STEAM_UI);
  const name = steam.appStore?.GetAppOverviewByGameID?.(id)?.display_name;
  return {
    game: id === STEAM_UI ? null : name ?? `game ${id}`,
    profile: id !== STEAM_UI && String(perf.nActiveProfileGameID) === id,
    frame_rate: Number(setting("frame_rate")),
    unlimited: Boolean(setting("unlimited")),
    tdp_on: Boolean(setting("tdp_on")),
    tdp: Number(setting("tdp")),
  };
}

export async function apply(wanted: Performance): Promise<Performance> {
  const perf = store();
  const before = await read();
  if (!before.game) throw new Error("no game is running");
  const own = () => String(perf.nActiveProfileGameID) === String(perf.nCurrentGameID);
  if (!own()) {                                 // never touch the settings that hold for all games
    perf.SetGameSpecificProfileEnabled(true);
    if (!(await until(own))) throw new Error("no profile for this game");
  }
  for (const key of Object.keys(FIELDS) as Key[]) {
    if (setting(key) != wanted[key]) await steam.SteamClient.Settings.SetSetting(encode(FIELDS[key][1], wanted[key]));
  }
  await until(() => (Object.keys(FIELDS) as Key[]).every((key) => setting(key) == wanted[key]));
  if (!wanted.profile) {
    perf.SetGameSpecificProfileEnabled(false);
    await until(() => !own());
  }
  return read();
}

/** Start a game the way a desktop shortcut does. */
export async function start(id: string): Promise<{ started: string }> {
  if (!/^\d+$/.test(id)) throw new Error("not a game id");
  steam.SteamClient.URL.ExecuteSteamURL(`steam://rungameid/${id}`);
  return { started: id };
}

/** Close the running game like "Exit game" in Steam's menu, by force only if the user has said Yes to that, too, and only if it is still the one the user was asked about. */
export async function stop(game: string, force = false, hanging?: string): Promise<{ stopped: string }> {
  if (hanging) {          // it has never shown a picture, so Steam does not call it the running one; our program has found its process
    if (!/^\d+$/.test(hanging)) throw new Error("not a game id");
    steam.SteamClient.Apps.TerminateApp(hanging, force);
    return { stopped: game };
  }
  const id = String(store().nCurrentGameID ?? STEAM_UI);
  if (id === STEAM_UI || (await read()).game !== game) throw new Error(`${game} is not the running game`);
  steam.SteamClient.Apps.TerminateApp(id, force);
  return { stopped: game };
}

const MENUS: Record<string, number> = { "menu:settings": 4, "menu:perf": 5, "menu:help": 6 } satisfies Record<string, QuickAccessTab>;

/** The launch options of a game of Steam's own, as its properties page shows them. */
async function options(appid: number): Promise<string> {
  return new Promise((done, failed) => {
    let listener: { unregister: () => void } | undefined;
    const end = setTimeout(() => { listener?.unregister(); failed(new Error("Steam gave no launch options")); }, 3000);
    listener = steam.SteamClient.Apps.RegisterForAppDetails(appid, (details: any) => {
      if (typeof details?.strLaunchOptions !== "string") return;
      clearTimeout(end);
      setTimeout(() => listener?.unregister(), 0);
      done(details.strLaunchOptions);
    });
  });
}

/** Read the launch options, or replace them if ``wanted`` is given. ``expected`` must be what is there: nothing unknown is overwritten. */
export async function launchOptions(appid: number, wanted?: string, expected?: string): Promise<{ options: string }> {
  if (!Number.isInteger(appid) || appid <= 0 || appid >= 2 ** 31) throw new Error("not a game of Steam");
  const before = await options(appid);
  if (wanted === undefined || wanted === before) return { options: before };
  if (expected !== before) throw new Error("the launch options have changed meanwhile");
  await steam.SteamClient.Apps.SetAppLaunchOptions(appid, wanted);
  for (let i = 0; i < 20; i++) {
    if ((await options(appid)) === wanted) return { options: wanted };
    await new Promise((later) => setTimeout(later, 100));
  }
  throw new Error("Steam did not take the launch options over");
}

/** Open a page of Steam's own interface or a tab of the Quick Access Menu. Only places to look at, nothing that does something by itself. */
export async function open(page: string): Promise<{ opened: string }> {
  if (page in MENUS) {
    Navigation.OpenQuickAccessMenu(MENUS[page]);
    return { opened: page };
  }
  if (!/^(\/(settings|library|downloads|storage|media|search|notes)(\/[\w-]+)*|\/app\/\d+\/properties\/(compatibility|localfiles|general))$/.test(page)) throw new Error("not a page to open");
  Navigation.Navigate(page);
  Navigation.CloseSideMenus();
  return { opened: page };
}

/** Decky's own list, the same object its pages use; not part of its interface for plugins, so it may be missing one day. */
function decky(): any {
  const state = steam.DeckyPluginLoader?.deckyState;
  if (!state?.publicState || !state.setActivePlugin) throw new Error("Decky's list of plugins was not found");
  return state;
}

/** The names of the plugins that Decky shows. Hidden ones stay hidden here, too. */
export async function plugins(): Promise<{ names: string[] }> {
  const { plugins: all, hiddenPlugins } = decky().publicState();
  return { names: all.map((plugin: any) => String(plugin.name)).filter((name: string) => !hiddenPlugins?.includes(name)) };
}

/** Open the page of one plugin in the Quick Access Menu. Nothing in it is touched. */
export async function openPlugin(name: string): Promise<{ opened: string }> {
  if (!(await plugins()).names.includes(name)) throw new Error("no such plugin");
  decky().setActivePlugin(name);
  Navigation.OpenQuickAccessMenu(QuickAccessTab.Decky);
  return { opened: name };
}
