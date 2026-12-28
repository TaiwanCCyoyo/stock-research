"""The shared base of new price studies: `market` (days, stocks, prices) and `trades` (bought, held, beside 0050).

A study brings how it picks its days; everything here is common to all of them. Once a study has used a definition that
decides numbers, that definition keeps its behaviour: a change gets a new name. Nothing here imports a study.
"""
