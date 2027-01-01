# Dashboard design

By default, Polywitness is a quiet, local, read-only tool for inspecting a wallet and the
order book behind a market. Energy, rhythm and motion are each 1 of 3. Plain
surfaces and steady spacing keep attention on the data. Controls change colour
on hover and press without animation.

- **Colour.** Blue marks the desktop action and cash-flow line. Green and rust help
  distinguish bids from asks, alongside their labels. Focus uses green on small screens.
  The page follows the system theme until Light or Dark is chosen for this page.
- **Layout.** The wallet and tape sit side by side when there is room to compare
  them. The desktop layout, called Terminal, places the tape beside the wallet, fills and ledger.
  At 850 CSS pixels or less, the Focus layout switches between Wallet, Tape and Activity.
  The tabs share the same data and preserve the selected time and ledger filter. Metric cards and dense rows reflow to give each
  amount room on one line. The full selected market name wraps under the picker.
  The lines and markets behind a total are links that narrow the ledger, with a button beside it that clears
  every filter. A claim check states its answer in words and disappears when the claim is edited.
- **Collection.** The collection block appears only when the dashboard allows it. The header then says so instead of
  Read only. One button names the next step, and Stop replaces it during a run. Screen readers hear changes of state, not the row count.
- **Type.** System sans-serif keeps labels legible and loads locally. Tabular
  numerals align amounts in tables and keep changing values steady. The cash-flow
  scale shows two decimal places. Terminal uses monospace for data, including
  wallet addresses and the receive time field.
- **Hierarchy.** Marked net leads a local audit because it includes open shares
  with known prices and gives the broadest view of the wallet result. A notice
  beside it flags incomplete estimates. The public summary leads with venue
  position PnL, the return figure available from that source.
- **Identity.** The wide eye mark, white on a blue tile in both themes, identifies the tool. It is also the
  browser tab icon. The footer states that the project is independent of Polymarket. The stepped bid and ask
  silhouette introduces the market tape with a shape specific to its data.

## Wallet overview

The overview is a separate page with its own look. It starts dark and has a Light switch. A labelled menu in the header
chooses the site: Polymarket, Hyperliquid or Pump.fun. The profile and the
profit chart stand side by side. Below them come four cards in one row: fees, rebates, redeems and rewards. The
wallet records and the period comparison follow. The four cards stand two by two at 1200 CSS pixels or less, and the
other groups become one column at 1000. At 740 or less the page has a bar at the bottom that shows one part at a time,
table rows become stacked cards, and the four cards stand below the chart in Overview and alone in Payments. The page
never scrolls sideways.

Totals of fees, rebates and rewards are Polymarket's own all-time figures. Counts, redeems and open positions come
from one page of a list each, so a card names the newest or largest rows it counted when there are more. A sum of part
of a list is never called a total. The parts load one after another, and a failed one leaves the others alone.
**Refresh** reads them again together with the all-time totals, so a card never mixes old and new figures. The open list
stays. If the new totals do not load, the old figures stay together. Finished positions worth $0 are counted apart, because a wallet can hold thousands.

**Remember this wallet** is off by default. Ticking it keeps the site and the address in this browser and loads them at
the next start. Clearing it removes both at once. The demo does not offer it
and ignores what was kept.

Changing the site empties the page at once, drops every late reply and sends nothing until **Load** is pressed. Each
site keeps its own address in the box while the page is open. An address that fits another site gets a sentence that
names that site. Parts that a site does not have are hidden, in the phone bar too.

Hyperliquid keeps the layout, with three cards: balances, fees paid and account mode. The account value says that it
includes vault deposits, and balances are never added to it. The fee card names the fills it counted, and says in
words when rebates were larger than fees. Day, week and month draw their own histories. Each starts at zero, so the chart
title becomes "Profit since" that start. Positions and
orders name the one exchange they show. When the other exchanges cannot be listed, the page says so and offers no choice.

Rows stay while the wallet does. A tab that is opened again shows them with the time they were read. **Load** and
**Refresh** make the tabs read again, and Refresh leaves the open list on screen.

Pump.fun has only the wallet card and the records. One sentence says why there is no profit figure. Trades wait for a
press, because reading them is slow. Coins are shown by a short address. A press copies the full one, which is also its
name for a screen reader. Each fee says whether it is already in the amount or comes on top.

The page shows the site's figures and says so. The label beside the all-time result names what it includes. Green
and red only repeat the sign of a figure, and an amount that rounds to zero has neither. Loading a wallet clears the
one before it. Rows come before the four cards, because the cards need the largest requests.

## Kalshi markets

A single column holds the list or the selected market. The notice above the filter stays
visible in both views. Before the first request it states independence and read-only
access, and points to Kalshi's terms. Exact figures sit under column headings on wide
screens and beside their labels in stacked rows at 740 pixels or less.

## Replay

A recording reports its earliest and latest receive times. The slider
previews milliseconds locally and requests a book on commit. An arrow key moves
it by one hundredth of the range. A known range can
contain gaps. Only the replay response determines whether depth is available.
When either bound is missing, use the exact millisecond field or Latest.
The depth chart compares cumulative shares by level from the center, up to
12 levels on each side. One-sided books still show their available rows.
The wallet chart covers the saved snapshot and does not change with tape time.
