# Summary of the Data Collection Process


The Lucky Bus is equipped with a Samsara vehicle tracking system that
provides real-time location information through a publicly accessible
fleet viewer. However, without access to the Samsara API, an alternative
method of data collection was necessary.

Using Python and Playwright, I developed an automated web scraping
script that extracts the bus’s current location address from the Samsara
fleet viewer and records it alongside a timestamp. The script is
deployed on an Amazon Web Services (AWS) virtual machine and operates
automatically during designated service hours, allowing historical
location data to be collected without manual intervention.

The resulting dataset is stored in
[location_data.csv](../data/location_data.csv) and serves as the raw
foundation for geospatial analysis, feature engineering, and machine
learning-based arrival time predictions.

## Cloud-Automated Location Scraping

The Python script is deployed on an AWS EC2 instance, allowing data
collection to run automatically without relying on a personal computer.
Headless Chromium and browser session reuse are used to minimize
computational overhead.

The script collects location data approximately every 15 seconds, Monday
through Friday, with two shifts, the morning shift (6:50 AM – 11:10 AM)
and the afternoon shift (2:50 PM – 7:10 PM).

Each window includes a 10-minute buffer to account for early departures
and late arrivals. Collection is paused outside these hours.

Estimated infrastructure costs are approximately \$12 per month, and
using the time frame above, a t3.micro instance with 10 GB of storage
and a public IPv4 address would cost to approximately \$4 per month.

## Python Script

The data collection process is implemented in [script.py](./script.py),
located in this directory.

The script uses Playwright to extract the bus’s current location from
the Samsara fleet viewer, records timestamped observations, and
incrementally stores the collected data in a CSV file. It also manages
collection schedules, browser sessions, and automatic error recovery to
support unattended operation.
