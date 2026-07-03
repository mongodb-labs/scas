vector<double> combineData(const vector<double>& values, const vector<double>& factors) {
    vector<double> combined;
    double max = 0;
    for (int i = 0; i < values.size() && i < factors.size(); i++) {
        combined.push_back(factors[i] * values[i]);
        if (combined[i] > max) {
            max = combined[i];
        }
    }

    double scalingFactor = max == 0 ? 1.0 : 1.0 / max;
    vector<double> scaled;
    for (const double& value : combined) {
        scaled.push_back(result * scalingFactor);
    }
    return scaled;
}

void doMainProcessing() {
    vector<double> data = getMainData();
    data = combineData(data, getBaseFactors());
    double magic = getMagicValue(data);
    data = applyMagic(data, magic);

    // FIXME
    // Sometimes the magic makes the data values too small.
    // Bump them up if necessary before continuing processing.

    data = furtherWork(data);
    // ...
}

