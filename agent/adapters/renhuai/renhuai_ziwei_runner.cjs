#!/usr/bin/env node
"use strict";

const fs = require("fs");
const path = require("path");
const Module = require("module");

function parseArgs(argv) {
  const args = { repo: process.env.DESTINY_RENHUAI_ZIWEI_PATH || "" };
  for (let i = 2; i < argv.length; i += 1) {
    const item = argv[i];
    if (item === "--repo") {
      args.repo = argv[++i] || "";
    } else if (item === "--json") {
      args.json = argv[++i] || "";
    }
  }
  return args;
}

function readStdin() {
  try {
    return fs.readFileSync(0, "utf8");
  } catch {
    return "";
  }
}

function fail(message, code = 1) {
  process.stderr.write(String(message || "unknown error") + "\n");
  process.exit(code);
}

function installTypeScriptLoader(repoRoot) {
  const ts = require("typescript");
  const originalResolveFilename = Module._resolveFilename;
  Module._resolveFilename = function resolveFilename(request, parent, isMain, options) {
    if (request.startsWith("@/")) {
      const mapped = path.join(repoRoot, request.slice(2));
      return originalResolveFilename.call(this, mapped, parent, isMain, options);
    }
    return originalResolveFilename.call(this, request, parent, isMain, options);
  };
  Module._extensions[".ts"] = function compileTypeScript(module, filename) {
    const source = fs.readFileSync(filename, "utf8");
    const output = ts.transpileModule(source, {
      compilerOptions: {
        module: ts.ModuleKind.CommonJS,
        moduleResolution: ts.ModuleResolutionKind.NodeJs,
        target: ts.ScriptTarget.ES2020,
        esModuleInterop: true,
        resolveJsonModule: true,
        jsx: ts.JsxEmit.React,
        skipLibCheck: true,
      },
      fileName: filename,
    }).outputText;
    module._compile(output, filename);
  };
  Module._initPaths();
}

const BRANCHES = [
  "\u5b50",
  "\u4e11",
  "\u5bc5",
  "\u536f",
  "\u8fb0",
  "\u5df3",
  "\u5348",
  "\u672a",
  "\u7533",
  "\u9149",
  "\u620c",
  "\u4ea5",
];

function palaceIdentity(palace) {
  if (!palace) return {};
  const branch = typeof palace.branch === "number"
    ? (BRANCHES[palace.branch] || String(palace.branch))
    : String(palace.branch ?? "");
  return {
    name: palace.name || "",
    branch,
    index: typeof palace.index === "number" ? palace.index : palace.branch,
  };
}

function starName(star) {
  if (!star || !star.name) return "";
  return String(star.name);
}

function normalizeChart(input, chart) {
  const palaces = Array.isArray(chart.palaces)
    ? chart.palaces.map((palace, index) => {
        const stars = Array.isArray(palace.stars) ? palace.stars : [];
        const majorStars = stars.filter((s) => s && s.type === "major").map(starName).filter(Boolean);
        const minorStars = stars.filter((s) => s && s.type !== "major").map(starName).filter(Boolean);
        const sihua = stars
          .filter((s) => s && s.siHua)
          .map((s) => ({ star: s.name, transform: s.siHua }));
        const row = {
          index,
          name: palace.name || "",
          branch: BRANCHES[palace.branch] || String(palace.branch ?? ""),
          earthlyBranch: BRANCHES[palace.branch] || String(palace.branch ?? ""),
          heavenlyStem: palace.stem,
          isMingPalace: Boolean(palace.isMingGong),
          isBodyPalace: Boolean(palace.isShenGong),
          majorStars,
          minorStars,
          sihua,
          luckCycles: palace.daXianAge
            ? { startAge: palace.daXianAge[0], endAge: palace.daXianAge[1] }
            : {},
          oppositeBranch: BRANCHES[palace.oppositeBranch] || "",
          isEmpty: Boolean(palace.isEmpty),
          borrowedFromBranch: BRANCHES[palace.borrowedFromBranch] || "",
          borrowedFromName: palace.borrowedFromName || "",
          borrowedStars: palace.borrowedStars || [],
        };
        return Object.fromEntries(Object.entries(row).filter(([, value]) => {
          if (value === null || value === undefined || value === "") return false;
          if (Array.isArray(value) && value.length === 0) return false;
          if (typeof value === "object" && !Array.isArray(value) && Object.keys(value).length === 0) return false;
          return true;
        }));
      })
    : [];
  const ming = palaces.find((p) => p.isMingPalace) || palaces.find((p) => p.index === chart.mingGongBranch);
  const shen = palaces.find((p) => p.isBodyPalace) || palaces.find((p) => p.index === chart.shenGongBranch);
  return {
    source: "renhuai-ziwei-doushu",
    schoolVariant: "NiHaiXia/Renhuai-offline",
    solarDate: input.solarDate,
    sourceSolarDate: input.sourceSolarDate,
    sourceClockTime: input.sourceClockTime,
    birthHour: input.hour,
    time: `${BRANCHES[input.hour] || input.hour}\u65f6`,
    timeBranch: BRANCHES[input.hour] || "",
    fiveElementsClass: chart.wuxingJuName || "",
    wuxingJu: chart.wuxingJu,
    mingGong: palaceIdentity(ming),
    shenGong: palaceIdentity(shen),
    ziweiPalace: palaceIdentity(palaces.find((p) => p.index === chart.ziweiPos)),
    lunarInfo: chart.lunarInfo || {},
    birthInfo: chart.birthInfo || {},
    palaceCount: palaces.length,
    palaces,
    luckCycles: Array.isArray(chart.daXians)
      ? chart.daXians.map((item) => ({
          startAge: item.startAge,
          endAge: item.endAge,
          palaceBranch: BRANCHES[item.palaceBranch] || String(item.palaceBranch ?? ""),
          palaceName: item.palaceName || "",
        }))
      : [],
    currentAge: chart.currentAge,
    currentDaXianIndex: chart.currentDaXianIndex,
    timeRule: input.timeRule,
    lateZiDateAdjusted: Boolean(input.lateZiDateAdjusted),
  };
}

const args = parseArgs(process.argv);
const repoRoot = path.resolve(args.repo || "");
if (!repoRoot || !fs.existsSync(repoRoot)) {
  fail(`Renhuai repository not found: ${repoRoot}`);
}
const algorithmPath = path.join(repoRoot, "lib", "ziwei", "algorithm.ts");
if (!fs.existsSync(algorithmPath)) {
  fail(`Renhuai algorithm.ts not found: ${algorithmPath}`);
}

installTypeScriptLoader(repoRoot);
process.chdir(repoRoot);

const rawInput = args.json || readStdin();
let input;
try {
  input = JSON.parse(rawInput);
} catch (error) {
  fail(`Invalid adapter JSON input: ${error.message}`);
}

try {
  const { generateChart } = require(algorithmPath);
  if (typeof generateChart !== "function") {
    fail("Renhuai generateChart export is not a function");
  }
  const chart = generateChart({
    year: Number(input.year),
    month: Number(input.month),
    day: Number(input.day),
    hour: Number(input.hour),
    gender: input.gender === "female" ? "female" : "male",
    name: input.name || undefined,
  });
  process.stdout.write(JSON.stringify({
    ok: true,
    source: "renhuai-ziwei-doushu",
    data: normalizeChart(input, chart),
  }));
} catch (error) {
  fail(error && error.stack ? error.stack : String(error));
}
