"""The shared base of new price studies: `market` (days, stocks, prices), `bars` (weeks, the three-bar bottom), `turnover`
(traded over market value), `volume` (how much was traded at each price, heavy zones), `trades` (bought, held, beside 0050),
`stops` (bought with a stop, in planned losses), `alignments` (the saved purchases of the bull alignments) and `compare`
(one group beside 0050 and the rest).

A study brings how it picks its days; everything here is common to all of them. Once a study has used a definition that
decides numbers, that definition keeps its behaviour: a change gets a new name. Nothing here imports a study.
"""
