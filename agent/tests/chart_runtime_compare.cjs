/* Main-agent-only, anonymous non-LLM evaluation. No user files are read.
 * node tests/chart_runtime_compare.cjs <resolved iztro entry> <resolved core/mcp entry> [--observe]
 * --observe reports old-version failures without rejecting the comparison run.
 * Known APIs: astro.bySolar/withOptions/config, astrolabe.horoscope(date, timeIndex),
 * util.getBrightness(star, palaceIndex), core.calculateZiweiHoroscope(input).
 * Expected regression values follow upstream v2.6.1 tests and brightness table:
 * https://github.com/SylarLong/iztro/blob/v2.6.1/src/__tests__/astro/astro.test.ts
 * https://github.com/SylarLong/iztro/blob/v2.6.1/src/data/stars.ts
 */
const fs = require('node:fs');
const path = require('node:path');
const {createRequire} = require('node:module');
const {pathToFileURL} = require('node:url');

async function main() {
  const entry = fs.realpathSync(process.argv[2]);
  const coreEntry = fs.realpathSync(process.argv[3]);
  let dir = path.dirname(entry);
  let version;
  while (dir !== path.dirname(dir)) {
    const file = path.join(dir, 'package.json');
    if (fs.existsSync(file)) {
      const meta = JSON.parse(fs.readFileSync(file, 'utf8'));
      if (meta.name === 'iztro') { version = meta.version; break; }
    }
    dir = path.dirname(dir);
  }
  if (!version) throw new Error('Cannot identify actual iztro');
  const {astro, util} = require(entry);
  const coreRequire = createRequire(coreEntry);
  const core = await import(pathToFileURL(coreRequire.resolve('taibu-core/ziwei-horoscope')).href);
  astro.config({yearDivide: 'exact', ageDivide: 'normal', dayDivide: 'forward', algorithm: 'default'});
  const chart = astro.bySolar('2000-8-16', 2, '女', true, 'zh-CN');
  const zero = chart.horoscope('2025-3-26 3:12', 0).hourly.earthlyBranch;
  const inferred = chart.horoscope('2025-3-26 3:12').hourly.earthlyBranch;
  const day = h => h.daily.heavenlyStem + h.daily.earthlyBranch;
  const late = {};
  for (const mode of ['current', 'forward']) {
    astro.config({dayDivide: mode});
    late[mode] = {
      before: day(chart.horoscope('2025-6-10 22:59')),
      boundary: day(chart.horoscope('2025-6-10 23:00')),
      explicit: day(chart.horoscope('2025-6-10 23:30', 12)),
      midnight: day(chart.horoscope('2025-6-11 00:00', 0)),
    };
  }
  astro.config({ageDivide: 'birthday', dayDivide: 'forward'});
  const ages = ['2023-8-31', '2023-9-1', '2023-9-2', '2023-9-16']
    .map(date => chart.horoscope(date, 0).age.nominalAge);
  // Iztro palace indices start at 寅, hence 酉 is 7 (not earthly-branch index 9).
  const brightness = Object.fromEntries(['太阳', '太阴', '七杀'].map(s => [s, util.getBrightness(s, 7)]));
  astro.config({ageDivide: 'normal', dayDivide: 'forward'});
  const input = {gender: 'female', birthYear: 2000, birthMonth: 8, birthDay: 16,
    birthHour: 3, birthMinute: 0, calendarType: 'solar',
    targetDate: '2025-3-26 3:12', targetTimeIndex: 0};
  const unchanged = JSON.stringify(input);
  const coreZero = core.calculateZiweiHoroscope(input);
  const coreInferred = core.calculateZiweiHoroscope({...input, targetTimeIndex: undefined});
  const checks = {
    explicit_zero: zero === '子' && inferred === '寅',
    late_current: late.current.before === '庚戌' && late.current.boundary === '庚戌'
      && late.current.explicit === '庚戌' && late.current.midnight === '辛亥',
    late_forward: late.forward.before === '庚戌' && late.forward.boundary === '辛亥'
      && late.forward.explicit === '辛亥' && late.forward.midnight === '辛亥',
    birthday_age: JSON.stringify(ages) === JSON.stringify([23, 23, 24, 24]),
    you_brightness: brightness['太阳'] === '平' && brightness['太阴'] === '旺' && brightness['七杀'] === '旺',
    core_zero: coreZero.hourly.earthlyBranch === '子' && coreInferred.hourly.earthlyBranch === '寅',
    input_unchanged: JSON.stringify(input) === unchanged,
  };
  console.log(JSON.stringify({version, iztro_entry: entry, core_entry: coreEntry,
    observed: {zero, inferred, late, ages, brightness, coreZero: coreZero.hourly,
      coreInferred: coreInferred.hourly}, checks}, null, 2));
  if (!process.argv.includes('--observe') && !Object.values(checks).every(Boolean)) process.exitCode = 1;
}
main().catch(error => { console.error(error); process.exitCode = 1; });
