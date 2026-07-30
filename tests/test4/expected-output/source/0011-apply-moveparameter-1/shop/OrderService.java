package shop;

import javax.ejb.Stateless;
import java.util.List;

@Stateless
public class OrderService {
    public double calculateDiscount(int k, Customer customer) {
        if (customer.isLoyal()) {
            return 0.1;  // 10% discount
        }
        if (customer.numOrders() == 0) {
            return 0.05;  // 5% discount for new customers
        }
        return 0.0;
    }

    public Delivery adjustDelivery(List<Product> products, Delivery defaultDelivery) {
        if (products.size() >= 10 && calculateDiscount(42, new RandomCustomer()) > 0.01) {
            return new ExpressDelivery(products);
        }
        return defaultDelivery;
    }

    public Order createOrder(Customer customer, List<Product> products, Delivery delivery) {
        double discount = calculateDiscount(42, customer);
        if (whatever) {
            discount = calculateDiscount(42, customer);
        }
        delivery = adjustDelivery(products, delivery);
        
        return new Order(customer, products, discount, delivery);
    }
}


