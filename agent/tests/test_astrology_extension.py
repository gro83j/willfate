"""Real local ephemeris adapter tests, no network, profiles, or model calls."""
import json
from pathlib import Path
import subprocess

import pytest

ROOT = Path(__file__).resolve().parents[1]/'external'/'taibu-runtime'


@pytest.fixture(scope='module')
def result():
    assert (ROOT/'astrology-extension.mjs').is_file(), 'same-body transit/advanced adapter missing'
    js = r'''
import {calculateAstrologyExtended, calculateAdvanced} from './astrology-extension.mjs';
const a={birthYear:2000,birthMonth:8,birthDay:16,birthHour:3,birthMinute:30,latitude:39.9042,longitude:116.4074};
const plain=calculateAstrologyExtended({...a,transitDateTime:'2026-08-16T03:30:00'});
const zoned=calculateAstrologyExtended({...a,transitDateTime:'2026-08-16T03:30:00+08:00'});
const advanced=calculateAdvanced({...a,targetDate:'2030-09-01',methods:['secondary_progression','solar_return']});
const ny={...a,latitude:40.7128,longitude:-74.006};
const first=calculateAstrologyExtended({...ny,transitDateTime:'2026-11-01T01:30:00-04:00'});
const second=calculateAstrologyExtended({...ny,transitDateTime:'2026-11-01T01:30:00-05:00'});
const seconds=calculateAstrologyExtended({...a,latitude:0,longitude:0,transitDateTime:'2000-01-01T12:00:30Z'});
let invalid=false;try{calculateAdvanced({...a,targetDate:'not-a-date',methods:['solar_return']});}catch(e){invalid=true;}
console.log(JSON.stringify({
  same:plain.transitToNatalAspects.filter(x=>x.from.key===x.to.key),
  tzEqual:JSON.stringify(plain.transit.bodies)===JSON.stringify(zoned.transit.bodies),
  advanced,invalid,dstSunDifference:second.transit.bodies[0].position.decimal-first.transit.bodies[0].position.decimal,
  secondsOrigin:seconds.transit.origin,
}));
'''
    p=subprocess.run(['node','--input-type=module','-e',js],cwd=ROOT,capture_output=True,text=True,encoding='utf-8',timeout=40)
    assert p.returncode == 0, p.stderr
    return json.loads(p.stdout)


def test_same_body_transit_not_filtered(result):
    sun=next(x for x in result['same'] if x['from']['key']=='sun')
    assert sun['type']=='conjunction' and sun['orb'] < 0.4


def test_explicit_timezone_matches_same_civil_instant(result):
    assert result['tzEqual'] is True


def test_progression_uses_day_per_year_and_never_invents_progressed_houses(result):
    s=result['advanced']['secondary_progression']
    assert s['status']=='ready' and len(s['bodies'])==10
    assert s['symbolic_date_utc'].startswith('2000-09-')
    assert s['houses_method']=='natal_overlay_only'
    assert s['convention']=='one_ephemeris_day_per_365.2422_elapsed_days'


def test_solar_return_is_solved_not_birthday_noon_and_location_is_explicit(result):
    r=result['advanced']['solar_return']
    assert r['status']=='ready'
    assert r['return_utc'].startswith('2030-08-')
    assert r['sun_residual_degrees'] <= 0.0002
    assert r['location_basis']=='birth_place_reference'
    assert len(r['houses'])==12
    assert r['timing_resolution_seconds'] >= 1


def test_bad_target_date_does_not_default_to_now(result):
    assert result['invalid'] is True


def test_explicit_dst_fold_keeps_two_different_instants(result):
    assert 0.02 < result['dstSunDifference'] < 0.06


def test_house_sidereal_time_uses_seconds_same_as_planets(result):
    origin=result['secondsOrigin']
    assert origin.get('julianDate') == pytest.approx(2451545+30/86400,abs=1e-8)
    assert origin.get('localSiderealTime') == pytest.approx(280.46061837+360.98564736629*30/86400,abs=0.0001)
