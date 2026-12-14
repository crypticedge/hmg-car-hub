"""EXPERIMENTAL: keep climate running by repeating remote starts, checking each one and alerting on trouble.

It never turns climate off because of a warning: a pet may be in the car. It cannot read the cabin temperature.
"""
import datetime, threading, time

import car
import markets, notify

CHECK_EVERY = 10 * 60      # status check while climate runs
RENEW_EARLY = 2 * 60       # restart this long before the current run ends
CONFIRM_AFTER = (45, 45)   # waits before looking for "on" after a start
STALE_AFTER = 20 * 60      # alert if the car has not reported for this long
RETRIES = 3
LOW_BATTERY = 30
DEFAULT_RUN = 30  # longer single starts are not honored


class Cancelled(Exception):
    pass


class Session:
    def __init__(self, temp, hours, segment, do=None, send=None, clock=time.time, wait=None):
        self.temp, self.segment = temp, segment
        self.do, self.send = do or car.do, send or notify.send
        self.clock, self.cancelled = clock, threading.Event()
        self._wait = wait or self.cancelled.wait
        self.end = clock() + hours * 3600
        self.run_end, self.odometer, self.warned = 0, None, set()
        self.message = 'Starting'

    def pause(self, seconds):
        self._wait(max(0, seconds))
        if self.cancelled.is_set():
            raise Cancelled()

    def call(self, action, **q):
        if self.cancelled.is_set():
            raise Cancelled()
        return self.do(action, dict(q, _source='Dog mode'))

    def alert(self, text, urgent=True):
        self.message = text
        self.send('Dog mode: ' + text, urgent)

    def once(self, key, text):
        if key not in self.warned:
            self.warned.add(key)
            self.alert(text)

    def status(self):
        s = self.call('status')
        if str(s.get('ev_battery_percentage', '')).isdigit() and int(s['ev_battery_percentage']) < LOW_BATTERY:
            self.once('battery', 'battery is at %s%%. Check on the car now.' % s['ev_battery_percentage'])
        try:
            age = self.clock() - datetime.datetime.fromisoformat(s['last_updated_at']).timestamp()
            if age > STALE_AFTER:
                self.once('stale', 'the car has not reported for %d minutes. Check on it.' % (age / 60))
            else:
                self.warned.discard('stale')
        except (KeyError, ValueError):
            pass
        return s

    def start_run(self, restart):
        """Start one run and confirm the car shows climate on."""
        if restart:
            try:
                self.call('stop')
            except Cancelled:
                raise
            except Exception:
                pass  # the start below is what matters, and it is checked
            self.run_end = 0  # climate is off now, so any retry has to start it again
            self.pause(45)
        minutes = int(min(self.segment, max(1, (self.end - self.clock()) // 60 + 1)))
        sent = self.clock()
        self.call('climate', temp=self.temp, minutes=minutes)
        for delay in CONFIRM_AFTER:
            self.pause(delay)
            s = self.status()
            if s.get('air_control_is_on') == 'True':
                self.run_end = sent + minutes * 60
                self.odometer = self.odometer or s.get('odometer')
                self.message = 'Climate confirmed on'
                notify.heartbeat()
                return
        raise RuntimeError('climate did not show as on after a start')

    def tick(self):
        """Wait for the next event. Returns False when the session is over."""
        renew = self.run_end - RENEW_EARLY
        final_run = self.run_end >= self.end
        warn = self.end - 600
        events = [self.clock() + CHECK_EVERY, self.end if final_run else renew]
        if 'ending' not in self.warned and warn > self.clock():
            events.append(warn)
        self.pause(min(events) - self.clock())
        if self.clock() >= warn:
            self.once('ending', 'ends in %d minutes. Go to the car.' % max(1, (self.end - self.clock()) / 60))
        if self.clock() >= self.end:
            return False
        if not final_run and self.clock() >= renew:
            self.start_run(restart=True)
            return True
        s = self.status()
        if self.odometer and s.get('odometer') != self.odometer:
            self.alert('ended because the car was driven.', urgent=False)
            self.cancelled.set()
            raise Cancelled()
        if s.get('air_control_is_on') != 'True':
            self.alert('climate turned off early. Trying to restart. Check on the car.')
            self.start_run(restart=False)
        else:
            notify.heartbeat()
        return True

    def run(self):
        failures = 0
        try:
            self.alert('starting. Check on the car often.', urgent=False)
            while True:
                try:
                    if failures and self.run_end > self.clock() and self.status().get('air_control_is_on') == 'True':
                        self.alert('contact restored, climate shows on.', urgent=False)
                        failures = 0
                    elif failures or not self.run_end:
                        # never send stop while recovering: that could turn off working climate
                        self.start_run(restart=False)
                        if failures:
                            self.alert('climate is back on.', urgent=False)
                        failures = 0
                    if not self.tick():
                        self.alert('finished. Climate is ending now.')
                        return
                except Cancelled:
                    raise
                except Exception as e:
                    failures += 1
                    if failures > RETRIES or 'Stopped to protect' in str(e):
                        self.alert('FAILED and gave up: %s. Climate may be OFF. Go to the car now.' % str(e)[:150])
                        return
                    self.alert('problem: %s. Retrying. Check on the car.' % str(e)[:150])
                    self.pause(60)
                    if self.clock() >= self.end:
                        self.alert('time is up and climate was not confirmed. Go to the car now.')
                        return
        except Cancelled:
            pass


class LongRun(Session):
    """A climate run longer than one start allows: back-to-back blocks.

    Unlike dog mode it never restarts a block that ended early, since someone may have stopped it on purpose.
    """
    label = 'Long run'

    def __init__(self, options, hours, segment, **kwargs):
        super().__init__(options.get('temp'), hours, segment, **kwargs)
        self.options = options

    def call(self, action, **q):
        if action == 'climate':
            q = dict(self.options, **q)
        return super().call(action, **q)

    def alert(self, text, urgent=True):
        self.message = text
        car.append_line('issues.jsonl', {'ts': car.stamp(), 'source': self.label, 'issue': text,
                                         'state': 'error' if urgent else 'cleared'})
        self.send('%s: %s' % (self.label, text), urgent)

    def driven(self, status):
        if self.odometer and status.get('odometer') != self.odometer:
            self.alert('ended because the car was driven.', urgent=False)
            return True
        return False

    def run(self):
        try:
            while True:
                self.start_run(restart=False)
                if self.end - self.run_end < 300:
                    self.message = 'On its last block'
                    return
                self.pause(self.run_end - 120 - self.clock())
                status = self.status()
                if self.driven(status):
                    return
                if status.get('air_control_is_on') != 'True':
                    self.alert('climate was off before the block finished, so it was not restarted.')
                    return
                self.pause(self.run_end + 60 - self.clock())
                if self.driven(self.status()):
                    return
        except Cancelled:
            pass
        except Exception as e:
            self.alert('ended on an error: %s' % str(e)[:150])


# ---------------------------------------------------------------- the one active session

ACTIVE = {'session': None, 'thread': None}


def running():
    return bool(ACTIVE['thread'] and ACTIVE['thread'].is_alive())


def launch(temp, hours, segment, options=None):
    session = LongRun(options, hours, segment) if options else Session(temp, hours, segment)

    def body():
        session.run()
        if not session.cancelled.is_set() and ACTIVE['session'] is session:
            car.write_json('dog.json', {})

    ACTIVE.update(session=session, thread=threading.Thread(target=body, daemon=True))
    car.write_json('dog.json', {'temp': temp, 'end': session.end, 'segment': segment, 'long': bool(options)})
    ACTIVE['thread'].start()


def start(q):
    if running():
        raise ValueError('Dog mode is already running')
    if str(q.get('ack')) not in ('True', 'true', '1'):
        raise ValueError('Tick the box to accept the dog mode warnings first')
    if not notify.settings()['tested']:
        raise ValueError('Set up phone alerts on the Setup page and send a test alert first')
    temp, hours = q.get('temp'), float(q.get('hours', 1))
    if not 0.25 <= hours <= 8:
        raise ValueError('Choose between 15 minutes and 8 hours')
    segment = min(int(q.get('segment') or DEFAULT_RUN), car.run_max())
    if segment < 10:
        raise ValueError('Each run must be at least 10 minutes')
    launch(markets.temperature(car.config(), temp), hours, segment)
    return state()


def start_long(q):
    car.climate_options(q)  # reject bad seat or temperature choices now
    minutes = min(int(q['minutes']), car.max_minutes())
    options = {k: v for k, v in q.items() if k not in ('action', 'minutes', '_source')}
    launch(markets.temperature(car.config(), options.get('temp')), minutes / 60, car.run_max(), options)
    return {'ok': 'Long run of %d minutes started in blocks of %d' % (minutes, car.run_max())}


def stop(reason='stopped by you.'):
    if running():
        ACTIVE['session'].cancelled.set()
        notify.send('%s: %s' % (getattr(ACTIVE['session'], 'label', 'Dog mode'), reason), False)
    car.write_json('dog.json', {})
    return state()


def state():
    s = ACTIVE['session']
    if not running():
        return {'active': False, 'last': s.message if s else '', 'kind': getattr(s, 'label', 'Dog mode')}
    return {'active': True, 'message': s.message, 'ends': int(s.end * 1000), 'kind': getattr(s, 'label', 'Dog mode')}


def resume():
    """After a service restart: say so, and carry on if time remains."""
    saved = car.read_json('dog.json', {})
    if not saved:
        return
    hours = (saved['end'] - time.time()) / 3600
    if saved.get('long'):
        # without knowing where the block stood, restarting could override what a person did since
        car.append_line('issues.jsonl', {'ts': car.stamp(), 'source': 'Long run', 'state': 'error',
                                         'issue': 'service restarted, so the long run ended.'})
        car.write_json('dog.json', {})
        return
    if hours <= 0:
        notify.send('Dog mode: the service was down when it should have ended. Check on the car.', True)
        car.write_json('dog.json', {})
        return
    notify.send('Dog mode: the service restarted. Resuming. Check on the car.', True)
    launch(saved['temp'], hours, saved['segment'])
