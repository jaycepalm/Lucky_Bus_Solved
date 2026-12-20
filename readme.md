# The Lucky Bus, Solved.


[![](./images/desktop-ui.png)](https://lucky-bus.duckdns.org/)

*Check out the [live application](https://lucky-bus.duckdns.org/).*

## Introduction

The Lucky Bus is a shuttle service connecting Irish Gold student housing
with the University of Notre Dame and surrounding areas. While the bus
operates on a published schedule and provides real-time location
tracking, neither necessarily tells me when I should leave my apartment
to catch it.

Rather than continue guessing, I decided to approach the problem through
machine learning.

This project combines automated cloud-based data collection, geospatial
analysis, feature engineering, and XGBoost regression to predict bus
arrival times using historical movement patterns and real-time location
data.

## Data Collection

The Lucky Bus is equipped with a Samsara vehicle tracking system that
provides real-time location information through a publicly accessible
fleet viewer. Without access to the underlying API, I developed an
alternative data collection method using Python and Playwright to
extract the bus’s location address directly from the webpage.

The collection script was deployed on an AWS EC2 instance, allowing
observations to be collected approximately every 15 seconds without
manual intervention.

Data collection operates Monday through Friday during designated morning
and afternoon service windows, with additional buffers to account for
schedule deviations.

Further details and the collection script can be found in the
[collection directory](./collection).

## Data Wrangling

The raw location data required several transformations before it could
be used for predictive modeling.

- Forward geocoding of location addresses into latitude and longitude
  coordinates.
- Standardization of timestamps to South Bend’s local time zone.
- Identification of location entry and departure events.
- Removal of incomplete observations and non-operational days.
- Organization of observations into morning and afternoon route windows.

One of the primary challenges was the discrepancy between geocoded
addresses and physical bus stop coordinates. Because the dataset is
derived from address-based positioning rather than direct GPS
measurements, identifying actual stop arrivals required additional
geospatial analysis.

The datasets are available in the [data directory](./data).

## XGBoost

An XGBoost regression model was developed to estimate the remaining
travel time between the bus’s current location and a selected bus stop.

### Feature Engineering

Predictive features include:

- Current latitude and longitude
- Previous bus locations
- Changes in geographic position
- Time elapsed between location observations
- Distance from the target bus stop
- Time of day
- Day of the week
- Route direction and service window
- Target bus stop

Historical arrivals were identified using geographic proximity to
designated stops. Each location observation was then matched with its
next detected arrival to calculate the target variable: minutes until
arrival.

### Model Training and Evaluation

The dataset was partitioned chronologically, using approximately 80% of
operating days for training and 20% for out-of-sample testing.

An initial model achieved the following results:

| Evaluation Metric            |       Result |
|------------------------------|-------------:|
| Mean Absolute Error          | 4.37 minutes |
| Root Mean Squared Error      | 7.28 minutes |
| R²                           |        0.827 |
| Predictions within 2 minutes |       41.42% |
| Predictions within 5 minutes |       74.02% |

These results provide a foundation for continued model refinement as
additional historical data becomes available.

The model development notebook and serialized XGBoost model can be found
in the [XGBoost directory](./XGBoost).

## User Interface

While developing the predictive model was the primary objective of this
project, a trained model sitting in a Jupyter notebook doesn’t actually
help me catch the bus.

I therefore employed some highly sophisticated prompt engineering
(otherwise known as vibe coding) to develop an interactive web
application demonstrating the model’s practical applications.

The application includes:

- Interactive route and bus stop visualization
- Live bus location tracking and estimated arrival times
- Trip planning and future arrival forecasts
- Arrival-time prediction intervals
- Automatic service-hour detection

The application serves as a practical demonstration of the underlying
machine learning model and, perhaps more importantly, something I can
actually use every morning.

The application source code can be found in the [app directory](./app).
