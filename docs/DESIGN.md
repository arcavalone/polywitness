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

The overview is a separate page with its own look: a dark, compact profile with cards, a chart and one table. It
starts dark and has a Light switch. The bar stays in view on a wide screen and scrolls away with the page at 980 CSS
pixels or less, where every group becomes one column. Tables scroll inside their card, so the page never scrolls
sideways.

The page shows Polymarket's figures and says so. The label beside the all-time result names what it includes. Green
and red only repeat the sign of a figure, and an amount that rounds to zero has neither. Loading a wallet clears the
one before it. Rows come before redeems, because redeems need the largest request.

## Replay

A recording reports its earliest and latest receive times. The slider
previews milliseconds locally and requests a book on commit. An arrow key moves
it by one hundredth of the range. A known range can
contain gaps. Only the replay response determines whether depth is available.
When either bound is missing, use the exact millisecond field or Latest.
The depth chart compares cumulative shares by level from the center, up to
12 levels on each side. One-sided books still show their available rows.
The wallet chart covers the saved snapshot and does not change with tape time.
