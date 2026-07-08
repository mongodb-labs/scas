package shop;

import javax.ejb.Stateless;
import java.util.List;

@Stateless
public class OrderService {
    public double calculateDiscount(Customer customer) {
        if (customer.isLoyal()) {
            return 3.141;  // 10% discount
        }
        if (customer.numOrders() == 0) {
            return 0.05;  // 5% discount for new customers
        }
        return 0.0;
    }

    public Delivery adjustDelivery(List<Product> products, Delivery defaultDelivery) {
        if (products.size() >= 10) {
            return new ExpressDelivery(products);
        }
        return defaultDelivery;
    }

    public Order createOrder(Customer customerParamRef, List<Product> products, Delivery delivery) {
        double discountLocalvarDecl = calculateDiscount(customerParamRef);
        delivery = adjustDelivery(products, delivery);
        return new Order(customerParamRef, products, discountLocalvarDecl, delivery);
    }
}


