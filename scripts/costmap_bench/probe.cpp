// Drive the pinned publisher from a separate process. Only measurements cross stdout.
#include <iostream>
#include <memory>
#include <string>
#include "nav2_costmap_2d/costmap_2d_publisher.hpp"

using Publisher = nav2_costmap_2d::Costmap2DPublisher;

static void matches(Publisher & p)
{
  std::cout << "[" << p.costmap_pub_->get_subscription_count() << ","
            << p.costmap_raw_pub_->get_subscription_count() << ","
            << p.costmap_update_pub_->get_subscription_count() << ","
            << p.costmap_raw_update_pub_->get_subscription_count() << "]";
}

static int drive()
{
  auto node = std::make_shared<nav2_util::LifecycleNode>("k7_source");
  nav2_costmap_2d::Costmap2D map(3, 2, 0.5, 0.0, 0.0, 0);
  map.setCost(1, 0, 254);
  Publisher publisher(node, &map, "map", "k7", false);
  publisher.on_activate();
  std::string command;
  while (std::getline(std::cin, command)) {
    if (command == "quit") {break;}
    if (command == "delta") {
      map.setCost(2, 1, 253);
      publisher.updateBounds(2, 3, 1, 2);
    } else if (command == "resize") {
      map.resizeMap(4, 2, 0.5, 0.0, 0.0);
      map.setCost(3, 1, 254);
    } else if (command != "initial" && command != "poll") {
      return 2;
    }
    std::cout << "K7 [";
    matches(publisher);
    if (command != "poll") {publisher.publishCostmap();}
    std::cout << ",";
    matches(publisher);
    std::cout << "]" << std::endl;
  }
  publisher.on_deactivate();
  return 0;
}

int main(int argc, char ** argv)
{
  rclcpp::init(argc, argv);
  int status = drive();
  rclcpp::shutdown();
  return status;
}
