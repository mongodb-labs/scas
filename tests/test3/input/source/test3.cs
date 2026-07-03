tuple<float, float> create_complex(float a, float b) {
    return (a, b);
}

tuple<tuple<float, float>, dict> func(float a, float b) {
    string timestamp = GetTimestamp(DateTime.Now);
    var c = (create_complex(a, b),
             new Dictionary<string, string>(){{"time", timestamp}});
    return c;
}

void process(float a, float b, float k) {
    var c = func(a, b);
    Console.WriteLine(c[0][0], c[0][1]);
    float norm = compute_norm(c[0][0], c[0][1]);
    Console.WriteLine(norm * k, "at", c[1]["time"]);
}

