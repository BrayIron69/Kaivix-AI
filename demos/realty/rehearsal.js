// Synthetic browser rehearsal. No calls, storage, free-text input or network.
function createRehearsal(greeting) {
  const homes = {
    cedar: {name: "Cedar House", detail: "18 Cedar Lane is a three-bedroom, two-bath house with a fenced yard and a two-car garage. The asking price is $425,000."},
    maple: {name: "Maple Loft", detail: "42 Maple Street is a two-bedroom, two-bath condo with an elevator and one assigned parking space. It's listed at $315,000 with a $240 monthly association fee."}
  };
  const numbers = ["202-555-0143", "202-555-0144"];
  const lead = {};
  let step = "home", pending = "", answer = greeting;
  const choices = {
    home: {cedar:"Tell me about Cedar House", maple:"What does Maple Loft cost?", unknown:"What about Pine Road?"},
    budget: {low:"Up to $350,000", high:"Up to $450,000", skip:"I'd rather skip budget", status:"Is it still available?"},
    mismatch: {change:"Tell me about Maple instead", search:"Keep my three-bedroom search"},
    timing: {soon:"Within 30 days", later:"In 3–6 months", skip:"Just exploring"},
    tour: {sat:"Saturday morning", eve:"A weekday evening", skip:"Information only"},
    preview: {yes:"Preview a note for the team", no:"No, that's all"},
    alias: {sam:"Use Sam", jordan:"Use Jordan", skip:"Keep it anonymous"},
    consent: {yes:"Use a sample number", no:"No contact, please"},
    verify: {yes:"That's correct", fix:"Correct the last digit", no:"Leave the number out"},
    review: {yes:"Looks right", cancel:"Discard the note"}
  };
  function options() {
    const picks = {...choices[step]};
    if (step === "review" && lead.phone) picks.fix = "Change the number";
    if (step === "review" && lead.tour && lead.tour !== "Information only") picks.clear = "Remove the tour request";
    if (["review","inbox"].includes(step) && !lead.private)
      picks.withdraw = "Don't contact me";
    if (step === "inbox" && lead.phone && !lead.private) {
      if (!acknowledged && owner === "Duty agent") picks.missed = "Simulate an unanswered callback request";
      if (!acknowledged) picks.accept = "Simulate agent acknowledgment";
    }
    return picks;
  }
  let owner = "Duty agent", acknowledged = false;
  function clear() {
    for (const key of Object.keys(lead)) delete lead[key];
    pending = "";
  }
  function show(next, text) { step = next; answer = text; }
  function timing() { show("timing", "When are you hoping to move?"); }
  function offer() { show("preview", "Would you like to preview the note a brokerage could receive?"); }
  function readback(number) {
    delete lead.phone;
    pending = number;
    const words = number.split("-").map(group => [...group].join(" ")).join(", ");
    show("verify", "The sample number is " + words + ". Is that correct?");
  }
  function review() {
    const tour = lead.tour === "Information only" ? "Information only." : lead.tour + " requested, no showing booked.";
    const contact = lead.phone ? "Confirmed sample ending in " + [...lead.phone.slice(-4)].join(" ") : "No contact";
    show("review", [lead.alias, lead.home, lead.budget, lead.timing].join(", ") + ". " + tour + " " + contact + ". Is this accurate?");
  }
  function choose(id) {
    const label = options()[id];
    if (!Object.hasOwn(options(), id)) throw new Error("Choice is not available");
    if (id === "missed") {
      owner = "Office manager";
      return show("inbox", "The duty agent didn't acknowledge the request. The simulated backup is now the office manager. Nobody was contacted.");
    }
    if (id === "accept") {
      acknowledged = true;
      return show("inbox", "The simulated " + owner.toLowerCase() + " acknowledged the request. No callback was made and no showing was booked.");
    }
    if (id === "withdraw" || (id === "no" && ["consent","verify"].includes(step))) {
      delete lead.phone;
      pending = "";
      lead.private = true;
      if (step === "inbox") show("inbox", "I've removed the sample number. The demo note now says no contact.");
      else review();
    } else if (id === "fix") {
      readback((pending || lead.phone) === numbers[0] ? numbers[1] : numbers[0]);
    } else if (id === "cancel" || (step === "preview" && id === "no")) {
      clear();
      show("closed", "Understood. No note was sent or kept.");
    } else if (step === "home") {
      if (id === "unknown") return show("home", "I only have details for Cedar House and Maple Loft. Would either of those help?");
      lead.home = homes[id].name;
      show("budget", homes[id].detail + " Do you have a price ceiling in mind?");
    } else if (step === "budget") {
      if (id === "status") return show("budget", "I can't verify live availability. We can still check whether it fits your budget.");
      lead.budget = id === "skip" ? "Undisclosed budget" : label;
      if (id === "low" && lead.home === homes.cedar.name)
        show("mismatch", "Cedar is above that limit. Maple is within it but has two bedrooms. Would you like to consider Maple?");
      else timing();
    } else if (step === "mismatch") {
      if (id === "change") {
        lead.home = homes.maple.name;
        show("timing", homes.maple.detail + " When are you hoping to move?");
      } else {
        lead.home = "Search for three bedrooms";
        timing();
      }
    } else if (step === "timing") {
      lead.timing = label;
      if (lead.home.startsWith("Search") || id === "skip") {
        lead.tour = "Information only";
        offer();
      } else show("tour", "I can note a preferred tour window, but I can't book a showing. What would work?");
    } else if (step === "tour") {
      lead.tour = label;
      offer();
    } else if (step === "preview") {
      show("alias", "Which fictional name should I use for the note?");
    } else if (step === "alias") {
      lead.alias = {sam:"Sam", jordan:"Jordan", skip:"Anonymous"}[id];
      show("consent", "Would you like to include a fictional callback number?");
    } else if (step === "consent") {
      readback(numbers[0]);
    } else if (step === "verify") {
      lead.phone = pending;
      pending = "";
      review();
    } else if (step === "review" && id === "clear") {
      lead.tour = "Information only";
      review();
    } else if (step === "review") {
      show("inbox", "Your preview is ready. Nothing was sent and no showing was booked.");
    }
  }
  function snapshot() {
    const inbox = step === "inbox" ? {...lead} : null;
    const assignment = inbox && inbox.phone && !inbox.private
      ? {owner, acknowledged} : null;
    return {step, answer, choices:options(), draft:{...lead}, inbox, assignment};
  }
  return {choose, snapshot};
}
if (typeof module !== "undefined") module.exports = createRehearsal;
