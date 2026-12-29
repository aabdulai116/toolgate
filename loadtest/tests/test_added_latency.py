import added_latency


def test_percentile_picks_from_sorted_times_in_milliseconds():
    times = []
    for index in range(1, 101):
        times.append(index / 1000)
    assert added_latency.percentile(times, 0.5) == 51
    assert added_latency.percentile(times, 0.99) == 99
    assert added_latency.percentile(times, 0.0) == 1
    assert added_latency.percentile(times, 1.0) == 100


def test_percentile_of_one_time():
    assert added_latency.percentile([0.004], 0.99) == 4
