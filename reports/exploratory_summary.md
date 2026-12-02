# Exploring Vélib’ Station Availability

We built an interactive map to explore how bike and dock availability changed across the Vélib’ network in October 2026. It uses 8,619 recorded snapshots and covers 1,507 stations in Paris and the surrounding suburbs.

## What the map shows

Larger circles represent stations with more docks. A pie chart shows how stations are distributed across the 20 Paris arrondissements, with a separate slice for stations outside Paris. Optional OpenStreetMap layers show where universities, offices, and tourist sites are concentrated.

The chart at the bottom shows the share of usable docks holding a bike, using the first snapshot in each 15-minute interval. Selecting a time recolors the stations from green when all docks are free to red when all usable docks are occupied. Gray marks stations without a usable reading. Playback runs at an adjustable speed and continues automatically to the next recorded day. Clicking a station shows how often it had at most one available bike or at most one free dock.

## An observation worth checking

Around noon on October 31, 134 stations had both rentals and returns disabled. Temporary closures had been announced for that day’s protest. Comparing the station codes in our data with the published closure list would show how much of the spike those announced closures explain.

## Next steps

We will match rainfall, temperature, and wind data to the station snapshots. Then we will compare two models that predict whether a station will be short of bikes or free docks five minutes later. Both models will use recent station readings, time, and weather. The second will also use information about nearby universities, offices, and tourist sites. We will train on earlier days and test on later days.

[Open the interactive map](station_map.html)
