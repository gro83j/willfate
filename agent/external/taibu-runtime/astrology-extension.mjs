// Local adapters over the installed MIT chart packages; no downloads or service.
import {createRequire} from 'node:module';
import {calculateAstrology} from './node_modules/taibu-core/dist/domains/astrology/calculate.js';
const require=createRequire(import.meta.url);
const moment=require('moment-timezone');
const tzLookup=require('tz-lookup');
const {Origin,Horoscope}=require('circular-natal-horoscope-js');
const DAY=86400000;
const ASPECTS=[['conjunction','合相',0,8],['opposition','对冲',180,8],['trine','三分',120,8],['square','四分',90,7],['sextile','六合',60,6]];
const signed=a=>((a+540)%360)-180;
const zoneFor=a=>Number.isFinite(a.latitude)&&Number.isFinite(a.longitude)?tzLookup(a.latitude,a.longitude):'Etc/UTC';
const point=p=>({key:p.key,label:p.label,category:p.category});
const SIGNS=['白羊座','金牛座','双子座','巨蟹座','狮子座','处女座','天秤座','天蝎座','射手座','摩羯座','水瓶座','双鱼座'];

function position(number) {
  if(!Number.isFinite(number)) throw new Error('ERR_ASTROLOGY_POSITION_MISSING');
  const n=((number%360)+360)%360;
  const format=x=>`${Math.floor(x)}°${String(Math.floor((x-Math.floor(x))*60)).padStart(2,'0')}`;
  return {decimal:n,absolute:format(n),withinSign:format(n%30)};
}

function exactTransit(template,instant,args) {
  const utc=moment.utc(instant),local=utc.clone().tz(zoneFor(args));
  const origin=new Origin({year:local.year(),month:local.month(),date:local.date(),hour:local.hour(),
    minute:local.minute(),second:local.second(),latitude:args.latitude,longitude:args.longitude});
  // Retain the explicit instant across a DST fold. The installed Origin helper
  // drops seconds from Julian/sidereal time; use its same GMST formula with a
  // full UTC Julian day so planets and houses refer to one instant.
  origin.utcTime=utc;origin.localTime=local;
  origin.utcTimeFormatted=utc.format();origin.localTimeFormatted=local.format();
  origin.julianDate=utc.valueOf()/DAY+2440587.5;
  const d=origin.julianDate-2451545,t=d/36525;
  origin.localSiderealTime=((280.46061837+360.98564736629*d+0.000387933*t*t-t*t*t/38710000+args.longitude)%360+360)%360;
  const keys=[...template.bodies,...template.points,...template.angles].map(p=>p.key);
  const h=new Horoscope({origin,houseSystem:'placidus',zodiac:'tropical',aspectPoints:keys,aspectWithPoints:keys,
    aspectTypes:ASPECTS.map(a=>a[0]),language:'en'});
  const factor=(old,entity)=>{
    const p=position(entity.ChartPosition.Ecliptic.DecimalDegrees);
    const signIndex=Math.floor(p.decimal/30)%12;
    const sign={key:entity.Sign.key,label:SIGNS[signIndex],element:['火','土','风','水'][signIndex%4],modality:['本位','固定','变动'][signIndex%3]};
    const out={...old,position:p,sign};
    if(entity.House) out.house=entity.House.id;
    return out;
  };
  const bodies=template.bodies.map(p=>factor(p,h.CelestialBodies[p.key]));
  const points=template.points.map(p=>factor(p,h.CelestialPoints[p.key]));
  const angles=template.angles.map(p=>factor(p,h.Angles[p.key]));
  const houses=h.Houses.map((p,i)=>{
    const start=position(p.ChartPosition.StartPosition.Ecliptic.DecimalDegrees);
    return {id:p.id,label:`第${p.id}宫`,start,end:position(p.ChartPosition.EndPosition.Ecliptic.DecimalDegrees),
      sign:{...template.houses[i]?.sign,key:p.Sign.key,label:SIGNS[Math.floor(start.decimal/30)%12]}};
  });
  return {...template,bodies,points,angles,houses,sunSign:bodies.find(p=>p.key==='sun').sign,
    origin:{...template.origin,localDateTime:local.format('YYYY-MM-DD HH:mm:ss'),utcDateTime:utc.toISOString(),
      julianDate:origin.julianDate,localSiderealTime:origin.localSiderealTime}};
}

function contact(from,to) {
  const actualAngle=Math.abs(signed(from.position.decimal-to.position.decimal));
  for(const [type,label,angle,maxOrb] of ASPECTS) {
    const orb=Math.abs(actualAngle-angle);
    if(orb<=maxOrb) return {type,label,from:point(from),to:point(to),orb:+orb.toFixed(4),actualAngle:+actualAngle.toFixed(4)};
  }
  return null;
}

export function calculateAstrologyExtended(args) {
  const input={...args};
  let explicitInstant=null;
  // Taibu 3.5.0 mistakes the sign capture for the offset hour. Normalize a
  // validated zoned instant to the engine's geographic local clock first.
  if(typeof input.transitDateTime==='string' && /(?:Z|[+-]\d\d:\d\d)$/.test(input.transitDateTime)) {
    const date=moment.parseZone(input.transitDateTime,moment.ISO_8601,true);
    if(!date.isValid()) throw new Error('ERR_ASTROLOGY_INVALID_TARGET: invalid ISO instant');
    explicitInstant=date.valueOf();
    input.transitDateTime=date.tz(zoneFor(input)).format('YYYY-MM-DDTHH:mm:ss');
  }
  const result=calculateAstrology(input);
  if(Number.isFinite(args.latitude)&&Number.isFinite(args.longitude)) {
    const instant=explicitInstant ?? moment.tz(result.transit.origin.localDateTime,'YYYY-MM-DD HH:mm:ss',true,zoneFor(args)).valueOf();
    result.transit=exactTransit(result.transit,instant,args);
  }
  const targets=[...result.natal.bodies,...result.natal.points,...result.natal.angles];
  result.transitToNatalAspects=[];
  for(const from of [...result.transit.bodies,...result.transit.points]) {
    for(const to of targets) {
      const found=contact(from,to);
      if(found) result.transitToNatalAspects.push(found);
    }
  }
  result.transitToNatalAspects.sort((a,b)=>a.orb-b.orb);
  return result;
}

export function houseOf(longitude,houses) {
  for(const h of houses) {
    const start=h.start.decimal,end=h.end.decimal;
    const width=(end-start+360)%360,offset=(longitude-start+360)%360;
    if(width>0&&offset<width) return h.id;
  }
  return null;
}

export function calculateAdvanced(args) {
  const target=moment.tz(args.targetDate,'YYYY-MM-DD',true,zoneFor(args)).hour(12);
  if(!target.isValid()) throw new Error('ERR_ASTROLOGY_INVALID_TARGET: targetDate must be YYYY-MM-DD');
  const baseline=calculateAstrologyExtended({...args,transitDateTime:target.toISOString()});
  const tz=baseline.natal.origin.derivedTimeZone;
  const birth=moment.tz(baseline.natal.origin.localDateTime,'YYYY-MM-DD HH:mm:ss',true,tz);
  if(target.valueOf()<birth.valueOf()) throw new Error('ERR_ASTROLOGY_TARGET_BEFORE_BIRTH');
  const at=ms=>calculateAstrologyExtended({...args,transitDateTime:new Date(ms).toISOString()});
  const output={engine:'taibu-core@3.5.0/circular-natal-horoscope-js',target_date:args.targetDate,
    warnings:['使用现有星历；数值求解容差不是独立天文精度验证，也不是事件必然性的证明。']};
  const methods=Array.isArray(args.methods)?args.methods:[];
  if(methods.includes('secondary_progression')) {
    const symbolic=birth.valueOf()+(target.valueOf()-birth.valueOf())/365.2422;
    const result=at(symbolic);
    const bodies=result.transit.bodies.map(({house,...p})=>({...p,natal_house:houseOf(p.position.decimal,baseline.natal.houses)}));
    const personal=new Set(['sun','moon','mercury','venus','mars']);
    output.secondary_progression={status:'ready',convention:'one_ephemeris_day_per_365.2422_elapsed_days',
      symbolic_date_utc:new Date(symbolic).toISOString(),houses_method:'natal_overlay_only',bodies,
      contacts:result.transitToNatalAspects.filter(a=>personal.has(a.from.key)),
      note:'只计算次限行星与本命宫位/本命点，不宣称已计算次限上升、天顶或推运宫头。'};
  }
  if(methods.includes('solar_return')) {
    const year=target.year();
    const day=Math.min(birth.date(),moment([year,birth.month()]).daysInMonth());
    const middle=moment.tz([year,birth.month(),day,birth.hour(),birth.minute(),birth.second()],tz).valueOf();
    const natalSun=baseline.natal.bodies.find(p=>p.key==='sun').position.decimal;
    const value=ms=>signed(at(ms).transit.bodies.find(p=>p.key==='sun').position.decimal-natalSun);
    let lo=middle-3*DAY,hi=middle+3*DAY;
    if(value(lo)>0||value(hi)<0) throw new Error('ERR_SOLAR_RETURN_NOT_BRACKETED');
    for(let i=0;i<25 && hi-lo>1000;i++) {
      const mid=(lo+hi)/2;
      if(value(mid)>=0) hi=mid; else lo=mid;
    }
    const instant=Math.round(((lo+hi)/2)/1000)*1000;
    const hasLat=args.returnLatitude!==undefined,hasLon=args.returnLongitude!==undefined;
    if(hasLat!==hasLon) throw new Error('ERR_SOLAR_RETURN_LOCATION: coordinates must be paired');
    const location=hasLat?{latitude:args.returnLatitude,longitude:args.returnLongitude}:{latitude:args.latitude,longitude:args.longitude};
    const result=calculateAstrologyExtended({...args,...location,transitDateTime:new Date(instant).toISOString()});
    const sun=result.transit.bodies.find(p=>p.key==='sun').position.decimal;
    const residual=Math.abs(signed(sun-natalSun));
    if(residual>0.0002) throw new Error('ERR_SOLAR_RETURN_RESIDUAL: search did not converge');
    output.solar_return={status:'ready',cycle_year:year,return_utc:new Date(instant).toISOString(),
      houses_epoch_utc:result.transit.origin.utcDateTime,
      sun_residual_degrees:residual,timing_resolution_seconds:Math.max(1,(hi-lo)/1000),
      location_basis:hasLat?'requested_return_location':'birth_place_reference',location,
      timezone:result.transit.origin.derivedTimeZone,house_system:'placidus',
      bodies:result.transit.bodies,houses:result.transit.houses,angles:result.transit.angles,
      note:hasLat?'按本轮指定返照地点计算。':'按已知出生地作返照参考，不代表现居地或返照时实际所在地。'};
  }
  return output;
}
