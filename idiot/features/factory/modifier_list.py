"""The modifiers players can collect. Each entry is name, rarity, lever, an
optional condition or drawback, and a one-line note; every number comes
from modifiers.STRENGTH.

Naming: plain words a real workplace would use. No fantasy, no hype, no
puns. Rarity shows in the numbers, never in a grander name.
"""
import re

from .modifiers import Modifier

C, U, R, L = "common", "uncommon", "rare", "legendary"

_ENTRIES = [
    # name, rarity, lever, condition, drawback, note

    # --- output ---
    ("Second Forklift", C, "output", None, None, "Two forklifts, half the waiting."),
    ("Bigger Bins", C, "output", None, None, "Fewer trips to empty them."),
    ("Shorter Breaks", C, "output", None, None, "Nobody's happy about it."),
    ("Wall Clock", C, "output", None, None, "Everyone can see what time it is."),
    ("Night Shift", C, "output", "8h", None, "The night crew doesn't talk much."),
    ("Quick Turnaround", C, "output", "2h", None, "In and out before lunch."),
    ("Cut Corners", C, "output", None, "quality", "It'll probably hold."),
    ("Conveyor Upgrade", U, "output", None, None, "Runs faster than the old one."),
    ("Shift Lead", U, "output", None, None, "Somebody's finally in charge."),
    ("Full House", U, "output", "full_crew", None, "Every station staffed."),
    ("Half-Day Rush", U, "output", "4h", None, "Four hours, no distractions."),
    ("Running Hot", U, "output", None, "breakdowns", "The machines sound annoyed."),
    ("Assembly Line", R, "output", None, None, "Everyone does one thing well."),
    ("Second Floor", R, "output", "large", None, "More room, more work."),
    ("Bonus Scheme", R, "output", None, "wages", "Paid per crate, and they know it."),
    ("Automated Line", L, "output", None, None, "The machines don't take lunch."),

    # --- quality ---
    ("Inspection Table", C, "quality", None, None, "Bad crates get pulled."),
    ("Better Tape", C, "quality", None, None, "The corners stay sealed."),
    ("Morning Crew", C, "quality", "4h", None, "Sharp until about noon."),
    ("Slow and Steady", C, "quality", None, "output", "Takes longer, looks better."),
    ("Quality Checklist", U, "quality", None, None, "Twelve boxes to tick."),
    ("Sanding Station", U, "quality", None, None, "No more splinters."),
    ("Small Team", U, "quality", "half_crew", None, "Everyone knows what everyone's doing."),
    ("Skilled Hires", U, "quality", None, "wages", "They cost more and they know it."),
    ("Foreman's Eye", R, "quality", None, None, "He notices everything."),
    ("Steady Hands", R, "quality", "6h", None, "Six hours, no rushing."),
    ("Hand Finished", R, "quality", None, "output", "Every crate checked twice."),
    ("Master Carpenter", L, "quality", None, None, "Thirty years on the job."),
    ("Inspection Team", L, "quality", "4h", None, "Three people with clipboards."),

    # --- wages ---
    ("Payroll Software", C, "wages", None, None, "Fewer mistakes, fewer bonuses."),
    ("Packed Lunches", C, "wages", None, None, "Saves on the canteen."),
    ("Interns", C, "wages", None, None, "They work for the experience."),
    ("Short Contracts", C, "wages", "2h", None, "Paid by the hour, gone by noon."),
    ("Family Business", C, "wages", "small", None, "Your cousin works cheap."),
    ("Temp Agency", C, "wages", None, "quality", "New faces every week."),
    ("Fixed Salaries", U, "wages", None, None, "No overtime surprises."),
    ("Flat Night Rate", U, "wages", "8h", None, "Same pay, any hour."),
    ("Weekend Rota", U, "wages", None, "rest", "Somebody's always on."),
    ("Part-Timers", U, "wages", None, "output", "Cheaper, and slower."),
    ("Profit Sharing", R, "wages", None, None, "They'll take less up front."),
    ("Bulk Hiring", R, "wages", "full_crew", None, "Hire twenty, pay less each."),
    ("Company Housing", L, "wages", None, None, "Rent comes out of their pay."),

    # --- supplies ---
    ("Bulk Pallets", C, "supplies", None, None, "Bought by the truckload."),
    ("Scrap Bin", C, "supplies", None, None, "Offcuts get used again."),
    ("Local Supplier", C, "supplies", None, None, "Ten minutes down the road."),
    ("Prepped Materials", C, "supplies", "6h", None, "Cut and ready before the shift."),
    ("Shared Warehouse", C, "supplies", "medium", None, "Split the rent with next door."),
    ("Cheap Nails", C, "supplies", None, "quality", "They bend sometimes."),
    ("Wholesale Account", U, "supplies", None, None, "Member pricing."),
    ("Inventory Sheet", U, "supplies", None, None, "No more double orders."),
    ("Off-Brand Oil", U, "supplies", None, "breakdowns", "Smells wrong, works fine."),
    ("Secondhand Stock", U, "supplies", None, "quality", "Some of it's fine."),
    ("Long-Term Deal", R, "supplies", None, None, "Locked in for five years."),
    ("Own Lumber Yard", R, "supplies", "large", None, "Straight from the yard."),
    ("Supplier Buyout", L, "supplies", None, None, "You own them now."),

    # --- breakdowns ---
    ("Spare Belts", C, "breakdowns", None, None, "Kept on a hook by the door."),
    ("Grease Monkey", C, "breakdowns", None, None, "Always has a rag in his pocket."),
    ("Maintenance Log", C, "breakdowns", None, None, "Written down, so it gets done."),
    ("Cool-Down Break", C, "breakdowns", "4h", None, "The machines get a rest too."),
    ("Extra Hands", C, "breakdowns", "full_crew", None, "Someone's always watching the press."),
    ("Safety Rules", C, "breakdowns", None, "output", "Slower, but nothing catches fire."),
    ("Service Contract", U, "breakdowns", None, None, "A guy comes every Tuesday."),
    ("New Bearings", U, "breakdowns", None, None, "Quiet for the first time in years."),
    ("On-Call Mechanic", U, "breakdowns", None, "wages", "Paid to wait around."),
    ("Preventive Maintenance", R, "breakdowns", None, None, "Fixed before it breaks."),
    ("Night Watchman", R, "breakdowns", "8h", None, "Checks the machines every hour."),
    ("Premium Parts", R, "breakdowns", None, "supplies", "Costs more, lasts longer."),
    ("Factory Engineer", L, "breakdowns", None, None, "Has a degree and uses it."),

    # --- repair ---
    ("Toolbox", C, "repair", None, None, "Everything in one place."),
    ("Duct Tape", C, "repair", None, None, "Fixes more than it should."),
    ("Repair Manual", C, "repair", None, None, "Someone finally read it."),
    ("Zip Ties", C, "repair", None, None, "Holds things together."),
    ("Handy Owner", C, "repair", "small", None, "You fix it yourself."),
    ("Patch Jobs", C, "repair", None, "breakdowns", "Cheap fixes, again and again."),
    ("Parts Shelf", U, "repair", None, None, "Spares on hand."),
    ("Welding Kit", U, "repair", None, None, "Bought it secondhand."),
    ("Day Mechanic", U, "repair", "6h", None, "Works the same hours you do."),
    ("Repair Shop", R, "repair", None, None, "Next door, and owes you a favor."),
    ("Spare Machine", R, "repair", None, "supplies", "Sits in the corner, just in case."),
    ("In-House Workshop", L, "repair", None, None, "You make your own parts now."),

    # --- tiredness ---
    ("Coffee Machine", U, "tiredness", "8h", None, "Free coffee, all night."),
    ("Stretch Breaks", U, "tiredness", "6h", None, "Five minutes every hour."),
    ("Easy Pace", U, "tiredness", None, "output", "Nobody's in a hurry."),
    ("Snack Cart", U, "tiredness", None, "supplies", "Comes around at three."),
    ("Break Room", R, "tiredness", None, None, "Couches, a fridge, a radio."),
    ("Ear Protection", R, "tiredness", None, None, "The press is quieter now."),
    ("Rotating Stations", R, "tiredness", "full_crew", None, "Nobody stands in one spot all day."),
    ("Hazard Pay", R, "tiredness", None, "wages", "Paid more, complains less."),
    ("Staff Canteen", L, "tiredness", None, None, "Hot meals, every shift."),
    ("Nap Room", L, "tiredness", "8h", None, "Twenty minutes, then back to work."),

    # --- rest ---
    ("Sick Days", C, "rest", None, None, "Take one, come back better."),
    ("Shorter Commute", C, "rest", None, None, "The bus stops out front."),
    ("Quiet Hours", C, "rest", None, None, "No machines after ten."),
    ("Staff Parking", C, "rest", "medium", None, "Close to the door."),
    ("Early Closing", C, "rest", None, "materials", "Lights off at five."),
    ("Health Plan", U, "rest", None, None, "Covers the back pain."),
    ("Paid Leave", U, "rest", None, None, "Two weeks a year."),
    ("Tight Crew", U, "rest", "small", None, "Like family, mostly."),
    ("Long Weekends", U, "rest", None, "output", "Back on Tuesday."),
    ("Gym Membership", R, "rest", None, None, "Some of them even go."),
    ("Staff Lounge", R, "rest", None, "upgrade", "Built where the new wing was going."),
    ("Four Day Week", L, "rest", None, None, "Nobody misses Fridays."),

    # --- market ---
    ("Sales Rep", C, "market", None, None, "Talks to buyers so you don't have to."),
    ("Price List", C, "market", None, None, "Printed and laminated."),
    ("Delivery Van", C, "market", None, None, "Spreads the crates around town."),
    ("Word of Mouth", C, "market", None, None, "Customers tell their friends."),
    ("Export License", C, "market", "large", None, "Some of it goes overseas."),
    ("Small Batches", C, "market", None, "output", "Never floods the market."),
    ("Buyer Network", U, "market", None, None, "Knows a guy in every town."),
    ("Warehouse Space", U, "market", None, None, "Sell when the price is right."),
    ("Repeat Customers", U, "market", None, None, "Same order every month."),
    ("Trade Shows", U, "market", None, "supplies", "Expensive booth, good contacts."),
    ("Distribution Deal", R, "market", None, None, "Three stores take everything."),
    ("Regional Brand", R, "market", "medium", None, "People ask for it by name."),
    ("Plain Packaging", R, "market", None, "quality", "No logo, sells anywhere."),
    ("Export Contract", L, "market", None, None, "Shipped by the container."),
    ("Brand Name", L, "market", None, "supplies", "Costs more to make, sells everywhere."),

    # --- crew ---
    ("Back Room", C, "crew", "small", None, "Cleared out the storage room."),
    ("Apprentice", C, "crew", None, "wages", "Learning on the job, slowly."),
    ("Crowded Floor", C, "crew", None, "breakdowns", "Elbow to elbow."),
    ("Folding Table", U, "crew", None, None, "Room for one more."),
    ("Job Fair", U, "crew", None, None, "Found someone good."),
    ("Referral Bonus", U, "crew", None, None, "Bring a friend."),
    ("Bigger Canteen", U, "crew", None, "supplies", "Seats everyone at once."),
    ("Extra Station", R, "crew", None, None, "Another bench, another worker."),
    ("Mezzanine", R, "crew", "large", None, "Built up instead of out."),
    ("Factory Extension", L, "crew", None, None, "Knocked through the back wall."),

    # --- materials (for /dig, /farm and /hunt) ---
    ("Metal Detector", C, "materials", None, None, "Beeps a lot."),
    ("Work Gloves", C, "materials", None, None, "Pick up anything."),
    ("Bigger Backpack", C, "materials", None, None, "Carries more home."),
    ("Hand Cart", C, "materials", None, None, "Wheels make everything easier."),
    ("Scrap Runs", C, "materials", "small", None, "Every Saturday morning."),
    ("Junk Collector", C, "materials", None, "supplies", "The yard's getting full."),
    ("Hunting Permit", U, "materials", None, None, "Legal, finally."),
    ("Better Shovel", U, "materials", None, None, "Steel blade, wooden handle."),
    ("Side Business", U, "materials", None, "market", "More time foraging than selling."),
    ("Scrapyard Contacts", R, "materials", None, None, "They call when something comes in."),
    ("Tool Shed", R, "materials", "medium", None, "Shared with the neighbors."),
    ("Salvage Rights", L, "materials", None, None, "Everything on the lot is yours."),

    # --- upgrade ---
    ("Building Permit", C, "upgrade", None, None, "Approved on the first try."),
    ("Contractor Friend", C, "upgrade", None, None, "Does it at cost."),
    ("Used Scaffolding", C, "upgrade", None, None, "Bought from a demolition job."),
    ("Starter Grant", C, "upgrade", "small", None, "The council likes small business."),
    ("Own Renovation", C, "upgrade", None, "repair", "Did it yourself, mostly."),
    ("Architect Plans", U, "upgrade", None, None, "Drawn once, used twice."),
    ("Bank Loan", U, "upgrade", None, None, "Low interest, long term."),
    ("Builders On Staff", U, "upgrade", None, "wages", "They build between jobs."),
    ("Construction Crew", R, "upgrade", None, None, "Your own, on call."),
    ("Zoning Approval", R, "upgrade", "medium", None, "Already cleared for more."),
    ("Prefab Wing", L, "upgrade", None, None, "Delivered on a truck."),
]


def _slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")


MODIFIERS: dict[str, Modifier] = {
    _slug(name): Modifier(_slug(name), name, rarity, note, lever, condition, drawback)
    for name, rarity, lever, condition, drawback, note in _ENTRIES
}


def get(mod_id: str) -> Modifier | None:
    return MODIFIERS.get(mod_id)
