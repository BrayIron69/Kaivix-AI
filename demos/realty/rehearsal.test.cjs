const {test} = require('node:test');
const assert = require('node:assert/strict');
const start = require('./rehearsal');
const config = require('./maya.json');
const page = require('./build.cjs');

function run(...steps) {
  const app = start(config.firstMessage);
  for (const action of steps) {
    assert.equal(app.snapshot().inbox, null);
    app.choose(action);
  }
  return app;
}
const buyer = ['cedar','high','soon','sat','yes','sam'];
test('offline build uses Maya greeting and includes no remote dependencies', () => {
  assert.ok(page.includes(config.firstMessage));
  assert.doesNotMatch(page, /<script[^>]+src|fetch\(|localStorage|sessionStorage|https?:\/\//i);
  assert.ok(!page.includes(config.toolIds[0]));
  assert.ok(!page.includes(config.instructions));
  assert.doesNotThrow(() => new Function(page.split('<script>')[1].split('</script>')[0]));
});
test('unknown address and availability questions do not create a lead or claim availability', () => {
  const app = run('unknown');
  assert.deepEqual(app.snapshot().draft, {});
  app.choose('maple');
  assert.match(app.snapshot().answer, /\$315,000/);
  app.choose('status');
  assert.match(app.snapshot().answer, /can't verify/);
  assert.equal(app.snapshot().step,'budget');
});
test('a smaller budget allows a change of home without losing the price ceiling', () => {
  const app = run('cedar','low','change','later','eve','yes','jordan','no','yes');
  assert.deepEqual(app.snapshot().inbox, {
    home:'Maple Loft', budget:'Up to $350,000', timing:'In 3–6 months',
    tour:'A weekday evening', alias:'Jordan', private:true
  });
});
test('a three-bedroom search skips tours and allows an anonymous note', () => {
  const {inbox} = run('cedar','low','search','soon','yes','skip','no','yes').snapshot();
  assert.equal(inbox.home,'Search for three bedrooms');
  assert.equal(inbox.tour,'Information only');
  assert.equal(inbox.alias,'Anonymous');
  assert.ok(!inbox.phone);
});
test('correction only reaches the inbox after readback and separate approval', () => {
  const app = run(...buyer,'yes','fix');
  assert.equal(app.snapshot().draft.phone, undefined);
  assert.match(app.snapshot().answer,/0 1 4 4/);
  app.choose('yes');
  assert.equal(app.snapshot().draft.phone,'202-555-0144');
  assert.equal(app.snapshot().inbox,null);
  assert.match(app.snapshot().answer,/no showing booked/);
  app.choose('yes');
  assert.equal(app.snapshot().inbox.phone,'202-555-0144');
  assert.ok(!JSON.stringify(app.snapshot()).includes('0143'));
  app.choose('withdraw');
  assert.equal(app.snapshot().inbox.phone, undefined);
  assert.equal(app.snapshot().inbox.private, true);
  assert.deepEqual(app.snapshot().choices,{});
});
test('decline, withdraw and discard clear the relevant fields', () => {
  for (const path of [['no'],['yes','no'],['yes','yes','withdraw'],['yes','yes','fix','no']]) {
    const app = run(...buyer,...path);
    assert.equal(app.snapshot().draft.phone, undefined);
    assert.equal(app.snapshot().draft.private,true);
    assert.throws(()=>app.choose('fix'));
    app.choose('clear');
    assert.equal(app.snapshot().draft.tour,'Information only');
    app.choose('cancel');
    assert.equal(app.snapshot().inbox,null);
    assert.deepEqual(app.snapshot().draft,{});
  }
});
test('stopping at the preview leaves no draft and a new inquiry is independent', () => {
  const old = run('maple','skip','skip','no');
  assert.equal(old.snapshot().step,'closed');
  assert.deepEqual(old.snapshot().draft,{});
  assert.ok(run(...buyer,'yes','yes','yes').snapshot().inbox);
  assert.deepEqual(run().snapshot().draft,{});
  assert.throws(()=>run().choose('yes'));
});
test('unanswered inquiries switch once to a simulated backup without booking', () => {
  const app = run(...buyer,'yes','fix','yes','yes');
  assert.deepEqual(app.snapshot().assignment,{owner:'Duty agent',acknowledged:false});
  app.choose('missed');
  assert.throws(()=>app.choose('missed'));
  assert.deepEqual(app.snapshot().assignment,{owner:'Office manager',acknowledged:false});
  assert.equal(app.snapshot().inbox.phone,'202-555-0144');
  app.choose('accept');
  assert.equal(app.snapshot().assignment.acknowledged,true);
  assert.match(app.snapshot().answer,/No callback was made/);
  app.choose('withdraw');
  assert.equal(app.snapshot().assignment,null);
  assert.equal(app.snapshot().inbox.phone,undefined);
  assert.deepEqual(app.snapshot().choices,{});
});
test('a claimed request does not escalate', () => {
  const app = run(...buyer,'yes','yes','yes');
  app.choose('accept');
  assert.throws(()=>app.choose('missed'));
  assert.deepEqual(app.snapshot().assignment,{owner:'Duty agent',acknowledged:true});
});
test('no permission or an unconfirmed number cannot trigger a simulated assignment', () => {
  for(const app of [run(...buyer,'no','yes'),run(...buyer,'yes','fix'),run(...buyer,'yes','yes')]){
    assert.equal(app.snapshot().assignment,null);
    assert.throws(()=>app.choose('accept'));
    assert.throws(()=>app.choose('missed'));
  }
});
