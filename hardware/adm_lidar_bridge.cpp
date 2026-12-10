
#include <atomic>
#include <chrono>
#include <csignal>
#include <cstdio>
#include <cstdlib>
#include <thread>

#include "sl_lidar.h"
#include "sl_lidar_driver.h"

using namespace sl;

static std::atomic<bool> running(true);

void handle_signal(int)
{
    running = false;
}

int main(int argc, char* argv[])
{
    const char* serial_port =
        (argc > 1) ? argv[1] : "/dev/rplidar";

    const sl_u32 baud_rate =
        (argc > 2)
        ? static_cast<sl_u32>(std::strtoul(argv[2], nullptr, 10))
        : 460800;

    signal(SIGINT, handle_signal);
    signal(SIGTERM, handle_signal);

    fprintf(stderr, "ADM LiDAR bridge starting.\n");
    fprintf(stderr, "Serial port: %s\n", serial_port);
    fprintf(stderr, "Baud rate: %u\n", baud_rate);

    ILidarDriver* driver = *createLidarDriver();

    if (!driver)
    {
        fprintf(stderr, "ERROR: Cannot create LiDAR driver.\n");
        return 1;
    }

    IChannel* channel =
        *createSerialPortChannel(serial_port, baud_rate);

    if (!channel)
    {
        fprintf(stderr, "ERROR: Cannot create serial channel.\n");
        delete driver;
        return 1;
    }

    sl_result result = driver->connect(channel);

    if (SL_IS_FAIL(result))
    {
        fprintf(stderr, "ERROR: Cannot connect to LiDAR. Code: %x\n",
                result);
        delete driver;
        return 1;
    }

    sl_lidar_response_device_info_t device_info;

    result = driver->getDeviceInfo(device_info);

    if (SL_IS_FAIL(result))
    {
        fprintf(stderr, "ERROR: Cannot retrieve device information.\n");
        driver->disconnect();
        delete driver;
        return 1;
    }

    fprintf(stderr, "LiDAR connected. Serial number: ");

    for (int i = 0; i < 16; ++i)
    {
        fprintf(stderr, "%02X", device_info.serialnum[i]);
    }

    fprintf(stderr, "\n");

    sl_lidar_response_device_health_t health;

    result = driver->getHealth(health);

    if (SL_IS_FAIL(result))
    {
        fprintf(stderr, "ERROR: Cannot retrieve LiDAR health.\n");
        driver->disconnect();
        delete driver;
        return 1;
    }

    if (health.status == SL_LIDAR_STATUS_ERROR)
    {
        fprintf(stderr, "ERROR: LiDAR reports an internal error.\n");
        driver->disconnect();
        delete driver;
        return 1;
    }

    fprintf(stderr, "LiDAR health status: %d\n", health.status);

    driver->setMotorSpeed();

    result = driver->startScan(0, 1);

    if (SL_IS_FAIL(result))
    {
        fprintf(stderr, "ERROR: Cannot start scanning. Code: %x\n",
                result);
        driver->setMotorSpeed(0);
        driver->disconnect();
        delete driver;
        return 1;
    }

    fprintf(stderr, "Continuous scanning started.\n");

    sl_lidar_response_measurement_node_hq_t nodes[8192];

    while (running)
    {
        size_t count = 8192;

        result = driver->grabScanDataHq(nodes, count);

        if (!running)
        {
            break;
        }

        if (SL_IS_FAIL(result))
        {
            std::this_thread::sleep_for(
                std::chrono::milliseconds(10)
            );
            continue;
        }

        driver->ascendScanData(nodes, count);

        const auto timestamp =
            std::chrono::duration_cast<std::chrono::nanoseconds>(
                std::chrono::steady_clock::now().time_since_epoch()
            ).count();

        // One JSON object represents one scan frame.
        printf("{\"type\":\"scan\",\"timestamp_ns\":%lld,\"points\":[",
               static_cast<long long>(timestamp));

        bool first_point = true;

        for (size_t i = 0; i < count; ++i)
        {
            const float distance_m =
                static_cast<float>(nodes[i].dist_mm_q2) / 4000.0f;

            if (distance_m <= 0.0f)
            {
                continue;
            }

            const float angle_deg =
                (nodes[i].angle_z_q14 * 90.0f) / 16384.0f;

            const int quality =
                nodes[i].quality >>
                SL_LIDAR_RESP_MEASUREMENT_QUALITY_SHIFT;

            if (!first_point)
            {
                putchar(',');
            }

            printf("[%.4f,%.4f,%d]",
                   angle_deg,
                   distance_m,
                   quality);

            first_point = false;
        }

        printf("]}\n");
        fflush(stdout);
    }

    fprintf(stderr, "Stopping LiDAR scan...\n");

    driver->stop();

    std::this_thread::sleep_for(
        std::chrono::milliseconds(200)
    );

    driver->setMotorSpeed(0);
    driver->disconnect();

    delete driver;

    fprintf(stderr, "ADM LiDAR bridge stopped.\n");

    return 0;
}
